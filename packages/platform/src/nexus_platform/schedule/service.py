"""Automation scheduling service (openspec 2026-12-09-automation-platform, phases 1-3).

Implements Option A (streamlined autonomous execution without approval suspension):
- ``read_only`` or ``auto_write`` task-level access policy;
- 5 schedule rule shapes (interval, daily, weekly multi-day, once, 5-field Vixie cron);
- durable ``cron_job_runs`` ledger with CAS cursor advancement, misfire & overlap policies;
- ``per_run`` (with optional ``carry_last_result``) and ``persistent`` automation sessions;
- prompt variable substitution, runtime limits, consecutive-failure & terminal-error circuit breaker;
- in-app notifications & proactive IM / Webhook delivery enqueue;
- Phase 3: natural-language ``stop_condition``, skill ``pre_script`` / ``script_only`` and ``context_from_job_id``.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from nexus_core.platform import Principal, new_id, utc_now
from nexus_platform.authz.audit import audit
from nexus_platform.errors import PlatformError
from nexus_platform.identity.service import principal_for_user, require_membership, require_tenant, resolve_user
from nexus_platform.orgs.access import is_space_manager
from nexus_platform.persistence.models import AgentRecord, MessageRecord, RunRecord, SessionRecord, UserRecord
from nexus_platform.persistence.models.schedule import (
    AutomationDeliveryRecord,
    CronJobRecord,
    CronJobRunRecord,
)
from .delivery import enqueue_deliveries, serialize_delivery, validate_delivery_config
from .notifications import create_notification
from .rules import (
    ScheduleError,
    is_within_active_hours,
    misfire_grace_seconds,
    next_after,
    parse,
    parse_active_hours,
    render_prompt,
    zone,
)

logger = logging.getLogger(__name__)

MAX_ACTIVE_JOBS = 10
MAX_PROMPT_CHARS = 4000
MAX_DESCRIPTION_CHARS = 500
MAX_STOP_CONDITION_CHARS = 500
MAX_ANSWER_SUMMARY_CHARS = 4000
DEFAULT_MAX_DURATION_MINUTES = 30
MAX_DURATION_MINUTES = 240
DEFAULT_RETENTION_RUNS = 200
#: A manual run is refused when the previous run started less than this many seconds ago.
RUN_NOW_MIN_SECONDS = 60
PREVIEW_MAX = 5
RUNS_MAX = 100
#: Due jobs handled by one scheduler tick.
TICK_BATCH = 20

VALID_SESSION_MODES = frozenset({'per_run', 'persistent'})
VALID_MISFIRE_POLICIES = frozenset({'skip', 'run_once'})
VALID_OVERLAP_POLICIES = frozenset({'skip', 'queue'})
VALID_ACCESS_LEVELS = frozenset({'read_only', 'auto_write'})
VALID_EXECUTION_MODES = frozenset({'agent', 'script_then_agent', 'script_only'})
VALID_TRIGGER_MODES = frozenset({'schedule', 'event', 'hybrid'})
ACTIVE_RUN_STATUSES = ('queued', 'running')
TERMINAL_CIRCUIT_ERRORS = frozenset({
    'model_authentication_failed',
    'model_credential_unavailable',
    'Forbidden',
    'NotFound',
    'Conflict',
})

#: Optional callback executed by the worker for ``script_only`` / ``script_then_agent`` jobs:
#: ``(job, job_run, pre_script_cfg) -> tuple[bool, str, str]`` returning ``(ok, stdout_or_summary, error_code)``.
ScriptRunner = Callable[[CronJobRecord, CronJobRunRecord, dict[str, Any]], tuple[bool, str, str]]


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _scan(prompt: str) -> None:
    """Refuse prompts that look like injected instructions."""
    try:
        from nexus_tools.threats import scan
    except ImportError:
        return
    if scan(prompt):
        raise ScheduleError('schedule_prompt_suspicious', 'the prompt contains phrasing that looks like an injected instruction')


def _validate_limits(raw: object) -> dict[str, Any]:
    if raw is None or raw == {}:
        return {'max_duration_minutes': DEFAULT_MAX_DURATION_MINUTES}
    if not isinstance(raw, dict):
        raise ScheduleError('schedule_invalid', 'limits must be an object')
    minutes = raw.get('max_duration_minutes', DEFAULT_MAX_DURATION_MINUTES)
    if minutes in (None, 0):
        minutes = DEFAULT_MAX_DURATION_MINUTES
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= MAX_DURATION_MINUTES:
        raise ScheduleError('schedule_invalid', f'max_duration_minutes must be 1-{MAX_DURATION_MINUTES}')
    return {'max_duration_minutes': minutes}


def _validate_pre_script(raw: object, execution_mode: str) -> dict[str, Any] | None:
    if execution_mode == 'agent':
        return None
    if not isinstance(raw, dict):
        raise ScheduleError('schedule_script_invalid', f'execution_mode={execution_mode} requires pre_script config')
    skill_name = str(raw.get('skill_name') or '').strip()
    script = str(raw.get('script') or '').strip()
    if not skill_name or len(skill_name) > 80:
        raise ScheduleError('schedule_script_invalid', 'pre_script.skill_name is required')
    if not script or len(script) > 200 or '..' in script or script.startswith('/'):
        raise ScheduleError('schedule_script_invalid', 'pre_script.script must be a safe relative script path inside the skill')
    args = raw.get('args', [])
    if not isinstance(args, list) or len(args) > 32 or not all(isinstance(a, str) and len(a) <= 500 for a in args):
        raise ScheduleError('schedule_script_invalid', 'pre_script.args must be a list of up to 32 strings')
    timeout = raw.get('timeout_seconds', 300)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 5 <= timeout <= 3600:
        raise ScheduleError('schedule_script_invalid', 'pre_script.timeout_seconds must be 5-3600')
    return {
        'skill_name': skill_name,
        'script': script,
        'args': list(args),
        'timeout_seconds': timeout,
        'skip_agent_on_empty': bool(raw.get('skip_agent_on_empty', False)),
    }


def _validate_stop_condition(raw: object) -> str | None:
    if raw is None:
        return None
    normalized = ' '.join(str(raw).split())
    if not normalized:
        return None
    if len(normalized) > MAX_STOP_CONDITION_CHARS:
        raise ScheduleError('schedule_invalid', f'stop_condition must be at most {MAX_STOP_CONDITION_CHARS} characters')
    _scan(normalized)
    return normalized


def _validate_end_at(raw: object) -> datetime | None:
    if raw is None or raw == '':
        return None
    if isinstance(raw, datetime):
        return _aware(raw)
    text = str(raw).strip()
    normalized = f'{text[:-1]}+00:00' if text.endswith('Z') else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        raise ScheduleError('schedule_invalid', 'end_at must be an ISO 8601 timestamp') from None
    return _aware(parsed)


def _check_context_from_cycle(db: Session, tenant_id: UUID, owner_user_id: UUID, self_id: UUID | None, target_id: UUID) -> None:
    """Verify ``context_from_job_id`` belongs to the same owner/tenant and does not form a cycle."""
    if self_id is not None and target_id == self_id:
        raise ScheduleError('schedule_context_cycle', 'a task cannot reference itself as context_from_job_id')
    seen: set[UUID] = {self_id} if self_id else set()
    cursor: UUID | None = target_id
    for _ in range(MAX_ACTIVE_JOBS + 5):
        if cursor is None:
            return
        if cursor in seen:
            raise ScheduleError('schedule_context_cycle', 'context_from_job_id forms a cycle')
        seen.add(cursor)
        upstream = db.get(CronJobRecord, cursor)
        if upstream is None or upstream.tenant_id != tenant_id or upstream.owner_user_id != owner_user_id:
            raise ScheduleError('schedule_context_invalid', 'context_from_job_id must be one of your own tasks in this space')
        cursor = upstream.context_from_job_id


def _view(job: CronJobRecord) -> dict[str, Any]:
    rule = parse(job.rule, min_minutes=1)
    return {
        'id': str(job.id),
        'name': job.name,
        'description': job.description or '',
        'schedule': rule.describe(),
        'timezone': job.timezone,
        'state': job.state,
        'session_mode': job.session_mode,
        'access_level': job.access_level,
        'next_run_at': job.next_run_at.isoformat() if job.next_run_at else None,
        'last_run_at': job.last_run_at.isoformat() if job.last_run_at else None,
        'last_success_at': job.last_success_at.isoformat() if job.last_success_at else None,
        'last_run_status': job.last_run_status or '',
        'run_count': job.run_count,
        'consecutive_failures': job.consecutive_failures,
        'last_error': job.last_error or '',
        'paused_reason': job.paused_reason or '',
    }


def _detail(db: Session, job: CronJobRecord) -> dict[str, Any]:
    agent = db.get(AgentRecord, job.agent_id)
    owner = db.get(UserRecord, job.owner_user_id)
    active_rows = db.scalars(select(CronJobRunRecord).where(
        CronJobRunRecord.job_id == job.id,
        CronJobRunRecord.status.in_(ACTIVE_RUN_STATUSES),
    ).order_by(CronJobRunRecord.created_at.desc()).limit(5)).all()
    for active_row in active_rows:
        _reconcile_job_run(db, active_row)
    active_status = next((r.status for r in active_rows if r.status in ACTIVE_RUN_STATUSES), '')
    return _view(job) | {
        'prompt': job.prompt,
        'rule': job.rule,
        'session_id': str(job.session_id) if job.session_id else None,
        'persistent_session_id': str(job.session_id) if job.session_id else '',
        'model_profile_id': str(job.model_profile_id) if job.model_profile_id else None,
        'carry_last_result': bool(job.carry_last_result),
        'misfire_policy': job.misfire_policy,
        'overlap_policy': job.overlap_policy,
        'limits': job.limits or {'max_duration_minutes': DEFAULT_MAX_DURATION_MINUTES},
        'max_runs': job.max_runs,
        'end_at': job.end_at.isoformat() if job.end_at else None,
        'max_consecutive_failures': job.max_consecutive_failures,
        'notify_on_success': bool(job.notify_on_success),
        'active_hours': job.active_hours,
        'delivery_config': job.delivery_config or {},
        'stop_condition': job.stop_condition,
        'execution_mode': job.execution_mode,
        'pre_script': job.pre_script,
        'context_from_job_id': str(job.context_from_job_id) if job.context_from_job_id else None,
        'trigger_mode': job.trigger_mode,
        'active_run_status': active_status,
        'created_at': job.created_at.isoformat(),
        'updated_at': (job.updated_at or job.created_at).isoformat(),
        'last_run_id': str(job.last_run_id) if job.last_run_id else None,
        'agent_id': str(agent.id) if agent else None,
        'agent_name': agent.name if agent else '',
        'owner_user_id': str(job.owner_user_id),
        'owner_name': getattr(owner, 'display_name', None) or '',
    }


def _serialize_job_run(row: CronJobRunRecord) -> dict[str, Any]:
    return {
        'id': str(row.id),
        'job_id': str(row.job_id),
        'scheduled_at': row.scheduled_at.isoformat(),
        'trigger_kind': row.trigger_kind,
        'status': row.status,
        'session_id': str(row.session_id) if row.session_id else None,
        'run_id': str(row.run_id) if row.run_id else None,
        'effective_config': row.effective_config or {},
        'answer': row.answer_summary or '',
        'error_code': row.error_code or '',
        'error': row.error_detail or row.error_code or '',
        'started_at': row.started_at.isoformat() if row.started_at else None,
        'ended_at': row.finished_at.isoformat() if row.finished_at else None,
        'finished_at': row.finished_at.isoformat() if row.finished_at else None,
        'created_at': row.created_at.isoformat(),
        'cancel_requested': False,
    }


def _member(db: Session, principal: Principal, tenant_id: UUID) -> UUID:
    user = resolve_user(db, principal)
    require_tenant(db, tenant_id)
    require_membership(db, tenant_id, user.id)
    return user.id


def _owned(db: Session, user_id: UUID, tenant_id: UUID, job_id: str, *, manager_may_see: bool = False) -> CronJobRecord:
    try:
        job = db.get(CronJobRecord, UUID(job_id))
    except ValueError:
        job = None
    if job is None or job.tenant_id != tenant_id:
        raise ScheduleError('schedule_not_found', 'no such scheduled task')
    if job.owner_user_id != user_id and not (manager_may_see and is_space_manager(db, tenant_id, user_id)):
        raise ScheduleError('schedule_not_found', 'no such scheduled task')
    return job


# ---------------------------------------------------------------- CRUD

def create_job(
    db: Session,
    principal: Principal,
    tenant_id: UUID,
    *,
    agent_id: UUID,
    name: str,
    prompt: str,
    rule: dict,
    timezone_name: str,
    description: str = '',
    model_profile_id: UUID | None = None,
    session_mode: str = 'per_run',
    carry_last_result: bool = False,
    misfire_policy: str = 'skip',
    overlap_policy: str = 'skip',
    access_level: str = 'read_only',
    limits: dict[str, Any] | None = None,
    max_runs: int | None = None,
    end_at: datetime | str | None = None,
    max_consecutive_failures: int = 3,
    notify_on_success: bool = False,
    active_hours: dict[str, Any] | None = None,
    delivery_config: dict[str, Any] | None = None,
    stop_condition: str | None = None,
    execution_mode: str = 'agent',
    pre_script: dict[str, Any] | None = None,
    context_from_job_id: UUID | str | None = None,
    trigger_mode: str = 'schedule',
) -> dict[str, Any]:
    """Create a scheduled automation (and fixed session when ``session_mode == 'persistent'``)."""
    from nexus_platform.sessions.service import create_session
    parsed = parse(rule)
    tz = zone(timezone_name)
    name = name.strip()
    description = (description or '').strip()
    prompt = (prompt or '').strip()
    if not name or len(name) > 120:
        raise ScheduleError('schedule_name_invalid', 'a name of up to 120 characters is required')
    if len(description) > MAX_DESCRIPTION_CHARS:
        raise ScheduleError('schedule_invalid', f'description must be at most {MAX_DESCRIPTION_CHARS} characters')
    if execution_mode not in VALID_EXECUTION_MODES:
        raise ScheduleError('schedule_invalid', f'execution_mode must be one of {sorted(VALID_EXECUTION_MODES)}')
    if execution_mode != 'script_only':
        if not prompt or len(prompt) > MAX_PROMPT_CHARS:
            raise ScheduleError('schedule_prompt_invalid', f'the prompt must be 1-{MAX_PROMPT_CHARS} characters')
        _scan(prompt)
    elif prompt:
        if len(prompt) > MAX_PROMPT_CHARS:
            raise ScheduleError('schedule_prompt_invalid', f'the prompt must be at most {MAX_PROMPT_CHARS} characters')
        _scan(prompt)
    if session_mode not in VALID_SESSION_MODES:
        raise ScheduleError('schedule_invalid', 'session_mode must be per_run or persistent')
    if misfire_policy not in VALID_MISFIRE_POLICIES:
        raise ScheduleError('schedule_invalid', 'misfire_policy must be skip or run_once')
    if overlap_policy not in VALID_OVERLAP_POLICIES:
        raise ScheduleError('schedule_invalid', 'overlap_policy must be skip or queue')
    if access_level not in VALID_ACCESS_LEVELS:
        raise ScheduleError('schedule_invalid', 'access_level must be read_only or auto_write')
    if trigger_mode not in VALID_TRIGGER_MODES:
        raise ScheduleError('schedule_invalid', 'trigger_mode must be schedule, event or hybrid')
    if max_runs is not None and (isinstance(max_runs, bool) or not isinstance(max_runs, int) or max_runs < 1):
        raise ScheduleError('schedule_invalid', 'max_runs must be >= 1')
    if isinstance(max_consecutive_failures, bool) or not isinstance(max_consecutive_failures, int) or not 0 <= max_consecutive_failures <= 20:
        raise ScheduleError('schedule_invalid', 'max_consecutive_failures must be 0-20')

    cleaned_limits = _validate_limits(limits)
    cleaned_end_at = _validate_end_at(end_at)
    cleaned_active_hours = parse_active_hours(active_hours)
    cleaned_delivery = validate_delivery_config(delivery_config)
    cleaned_stop = _validate_stop_condition(stop_condition)
    cleaned_script = _validate_pre_script(pre_script, execution_mode)

    now = utc_now()
    if cleaned_end_at is not None and cleaned_end_at <= now:
        raise ScheduleError('schedule_invalid', 'end_at must be in the future')
    first_fire = None if trigger_mode == 'event' else next_after(parsed, tz, now)
    if trigger_mode != 'event' and first_fire is None:
        raise ScheduleError('schedule_invalid', 'the scheduled time must be in the future')
    if first_fire is not None and cleaned_end_at is not None and first_fire > cleaned_end_at:
        raise ScheduleError('schedule_invalid', 'next run is after end_at')

    parsed_ctx_job: UUID | None = None
    if context_from_job_id:
        try:
            parsed_ctx_job = context_from_job_id if isinstance(context_from_job_id, UUID) else UUID(str(context_from_job_id))
        except ValueError:
            raise ScheduleError('schedule_context_invalid', 'context_from_job_id is not a valid UUID') from None

    with db.begin():
        user = resolve_user(db, principal)
        require_tenant(db, tenant_id)
        require_membership(db, tenant_id, user.id)
        active = len(db.scalars(select(CronJobRecord.id).where(
            CronJobRecord.tenant_id == tenant_id, CronJobRecord.owner_user_id == user.id, CronJobRecord.state == 'active')).all())
        if active >= MAX_ACTIVE_JOBS:
            raise ScheduleError('schedule_limit_reached', f'at most {MAX_ACTIVE_JOBS} active scheduled tasks per person')
        if parsed_ctx_job is not None:
            _check_context_from_cycle(db, tenant_id, user.id, None, parsed_ctx_job)
        # Validate agent & model authorization upfront even in per_run mode.
        agent = db.scalar(select(AgentRecord).where(AgentRecord.id == agent_id, AgentRecord.tenant_id == tenant_id))
        if agent is None or agent.status == 'archived':
            raise ScheduleError('schedule_agent_not_found', 'no such agent in this space')
        from nexus_platform.agents.access import require_agent_permission
        from nexus_platform.models.provider_settings import authorize_model
        require_agent_permission(db, tenant_id, user.id, agent, 'run')
        target_model = model_profile_id or agent.model_profile_id
        if target_model is not None:
            authorize_model(db, tenant_id, user.id, target_model)

    fixed_session_id: UUID | None = None
    if session_mode == 'persistent':
        session = create_session(db, principal, tenant_id, agent_id=agent_id, title=f'[定时] {name}', kind='automation')
        fixed_session_id = session.id

    with db.begin():
        job = CronJobRecord(
            id=new_id(),
            tenant_id=tenant_id,
            owner_user_id=user.id,
            agent_id=agent_id,
            model_profile_id=model_profile_id,
            session_id=fixed_session_id,
            name=name,
            description=description,
            prompt=prompt,
            rule=parsed.as_dict(),
            timezone=timezone_name,
            state='active',
            session_mode=session_mode,
            carry_last_result=bool(carry_last_result) if session_mode == 'per_run' else False,
            misfire_policy=misfire_policy,
            overlap_policy=overlap_policy,
            access_level=access_level,
            limits=cleaned_limits,
            max_runs=max_runs,
            end_at=cleaned_end_at,
            next_run_at=first_fire,
            max_consecutive_failures=max_consecutive_failures,
            notify_on_success=bool(notify_on_success),
            active_hours=cleaned_active_hours,
            delivery_config=cleaned_delivery,
            stop_condition=cleaned_stop,
            execution_mode=execution_mode,
            pre_script=cleaned_script,
            context_from_job_id=parsed_ctx_job,
            trigger_mode=trigger_mode,
            version=1,
            created_at=now,
            updated_at=now,
        )
        db.add(job)
        db.flush()
        audit(db, tenant_id, user.id, 'schedule.created', 'cron_job', str(job.id), {
            'rule': parsed.as_dict(), 'session_mode': session_mode, 'access_level': access_level,
            'execution_mode': execution_mode, 'trigger_mode': trigger_mode,
        })
        return _view(job)


def list_jobs(db: Session, principal: Principal, tenant_id: UUID) -> list[dict[str, Any]]:
    with db.begin():
        user = resolve_user(db, principal)
        require_membership(db, tenant_id, user.id)
        jobs = db.scalars(select(CronJobRecord).where(
            CronJobRecord.tenant_id == tenant_id, CronJobRecord.owner_user_id == user.id
        ).order_by(CronJobRecord.created_at)).all()
        return [_view(job) for job in jobs]


def change_state(db: Session, principal: Principal, tenant_id: UUID, job_id: str, action: str) -> dict[str, Any]:
    """``pause``, ``resume`` or ``delete`` a job owned by the caller (managers may pause any job)."""
    now = utc_now()
    with db.begin():
        user = resolve_user(db, principal)
        require_membership(db, tenant_id, user.id)
        job = _owned(db, user.id, tenant_id, job_id, manager_may_see=action == 'pause')
        if job.owner_user_id != user.id:
            job.state = 'paused'
            job.paused_reason = 'paused_by_manager'
            job.version += 1
            job.updated_at = now
            audit(db, tenant_id, user.id, 'schedule.paused', 'cron_job', job_id,
                  {'by_manager': True, 'owner': str(job.owner_user_id)})
            return _view(job)
        if action == 'delete':
            view = _view(job)
            db.delete(job)
            audit(db, tenant_id, user.id, 'schedule.deleted', 'cron_job', job_id, {})
            return view | {'state': 'deleted'}
        if action == 'pause':
            job.state = 'paused'
            job.version += 1
            job.updated_at = now
        elif action == 'resume':
            active = len(db.scalars(select(CronJobRecord.id).where(
                CronJobRecord.tenant_id == tenant_id, CronJobRecord.owner_user_id == user.id,
                CronJobRecord.state == 'active')).all())
            if job.state != 'active' and active >= MAX_ACTIVE_JOBS:
                raise ScheduleError('schedule_limit_reached', f'at most {MAX_ACTIVE_JOBS} active scheduled tasks per person')
            parsed = parse(job.rule, min_minutes=1)
            nxt = None if job.trigger_mode == 'event' else next_after(parsed, zone(job.timezone), now)
            if job.trigger_mode != 'event' and nxt is None:
                raise ScheduleError('schedule_completed', 'this one-shot schedule has already passed and cannot be resumed')
            job.state = 'active'
            job.last_error = ''
            job.paused_reason = ''
            job.consecutive_failures = 0
            job.next_run_at = nxt
            job.version += 1
            job.updated_at = now
        else:
            raise ScheduleError('schedule_action_invalid', 'action must be pause, resume or delete')
        audit(db, tenant_id, user.id, f'schedule.{action}d', 'cron_job', job_id, {})
        return _view(job)


def stop_current_job(db: Session, principal: Principal, tenant_id: UUID, job_id: str, reason: str) -> dict[str, Any]:
    """Phase 3: mark a running automation completed when its natural-language ``stop_condition`` is met."""
    now = utc_now()
    reason_clean = ' '.join((reason or '').split())[:200] or 'stop condition satisfied'
    with db.begin():
        user = resolve_user(db, principal)
        require_membership(db, tenant_id, user.id)
        job = _owned(db, user.id, tenant_id, job_id)
        job.state = 'completed'
        job.next_run_at = None
        job.paused_reason = f'stop_condition_met: {reason_clean}'[:240]
        job.version += 1
        job.updated_at = now
        audit(db, tenant_id, user.id, 'schedule.stopped_by_condition', 'cron_job', job_id, {'reason': reason_clean})
        create_notification(
            db,
            tenant_id=tenant_id,
            user_id=job.owner_user_id,
            kind='automation.paused',
            title=f'自动任务「{job.name}」已满足停止条件',
            body=reason_clean,
            link=f'/platform/automations/{job.id}',
            source_type='automation',
            source_id=str(job.id),
            now=now,
        )
        return _view(job)


def is_scheduled_session(factory: sessionmaker, session_id: UUID | None) -> bool:
    """Whether ``session_id`` belongs to an automation (``per_run`` or ``persistent``)."""
    if session_id is None:
        return False
    try:
        with factory() as db:
            row = db.get(SessionRecord, session_id)
            if row is not None and getattr(row, 'kind', 'chat') == 'automation':
                return True
            return db.scalar(select(CronJobRecord.id).where(CronJobRecord.session_id == session_id).limit(1)) is not None
    except SQLAlchemyError:
        return False


# ---------------------------------------------------------------- execution helpers

def _latest_succeeded_summary(db: Session, job_id: UUID) -> str:
    row = db.scalar(select(CronJobRunRecord).where(
        CronJobRunRecord.job_id == job_id,
        CronJobRunRecord.status == 'succeeded',
        CronJobRunRecord.answer_summary != '',
    ).order_by(CronJobRunRecord.finished_at.desc(), CronJobRunRecord.created_at.desc()).limit(1))
    return row.answer_summary if row else ''


def _compose_run_message(
    db: Session,
    job: CronJobRecord,
    job_run: CronJobRunRecord,
    *,
    now: datetime,
    event_payload: str | None = None,
    pre_script_output: str | None = None,
) -> str:
    base = render_prompt(
        job.prompt,
        now=now,
        timezone_name=job.timezone,
        automation_name=job.name,
        run_id=str(job_run.id),
        last_run_at=job.last_run_at,
        last_success_at=job.last_success_at,
        event_payload=event_payload,
    )
    sections: list[str] = []
    # Runtime context header (never mutates agent template)
    tz = zone(job.timezone)
    local_ts = _aware(now).astimezone(tz).strftime('%Y-%m-%d %H:%M:%S %Z')
    sections.append(
        f'[自动任务运行说明] 任务名称：{job.name}；触发方式：{job_run.trigger_kind}；触发时间：{local_ts}；'
        '当前为无人值守自动运行，没有在线用户可回复提问，请直接完成任务并输出完整结论；如遇信息缺失或权限受限请如实说明。'
    )
    if job.session_mode == 'per_run' and job.carry_last_result:
        last_summary = _latest_succeeded_summary(db, job.id)
        if last_summary:
            sections.append(f'<last_run_result>\n{last_summary[:MAX_ANSWER_SUMMARY_CHARS]}\n</last_run_result>')
    if job.context_from_job_id is not None:
        upstream = db.get(CronJobRecord, job.context_from_job_id)
        if upstream is not None:
            up_summary = _latest_succeeded_summary(db, upstream.id)
            if up_summary:
                sections.append(
                    f'<upstream_task name="{upstream.name}">\n{up_summary[:MAX_ANSWER_SUMMARY_CHARS]}\n</upstream_task>'
                )
            else:
                sections.append(f'<upstream_task name="{upstream.name}">尚无成功运行结果。</upstream_task>')
    if pre_script_output:
        sections.append(f'<pre_script_output>\n{pre_script_output[:MAX_ANSWER_SUMMARY_CHARS]}\n</pre_script_output>')
    if event_payload is not None and '{{event_payload}}' not in job.prompt:
        sections.append(f'<trigger_event_payload>\n{event_payload}\n</trigger_event_payload>')
    sections.append(base)
    if job.stop_condition:
        sections.append(
            f'\n[用户停止条件] 当以下条件成立时，请在结论中明确说明，并调用 schedule_stop_current 停止后续调度：{job.stop_condition}'
        )
    return '\n\n'.join(sections)


def _suspend_job(
    db: Session,
    job: CronJobRecord,
    *,
    reason: str,
    now: datetime,
    job_run: CronJobRunRecord | None = None,
) -> None:
    job.state = 'suspended'
    job.last_error = reason[:120]
    job.paused_reason = reason[:240]
    job.version += 1
    job.updated_at = now
    audit(db, job.tenant_id, job.owner_user_id, 'schedule.suspended', 'cron_job', str(job.id),
          {'reason': job.paused_reason}, result='failure')
    create_notification(
        db,
        tenant_id=job.tenant_id,
        user_id=job.owner_user_id,
        kind='automation.paused',
        title=f'自动任务「{job.name}」已自动暂停',
        body=f'原因：{job.paused_reason}',
        link=f'/platform/automations/{job.id}',
        source_type='automation',
        source_id=str(job.id),
        now=now,
    )
    if job_run is not None:
        enqueue_deliveries(db, job, job_run, event_kind='paused', summary_text=job.paused_reason, now=now)


def _complete_script_only_run(
    db: Session,
    job: CronJobRecord,
    job_run: CronJobRunRecord,
    *,
    ok: bool,
    output: str,
    error_code: str,
    now: datetime,
) -> None:
    job_run.started_at = job_run.started_at or now
    job_run.finished_at = now
    if ok:
        job_run.status = 'succeeded'
        job_run.answer_summary = output[:MAX_ANSWER_SUMMARY_CHARS]
        job_run.error_code = ''
        job_run.error_detail = ''
    else:
        job_run.status = 'failed'
        job_run.error_code = (error_code or 'script_failed')[:80]
        job_run.error_detail = output[:500]
    _apply_terminal_bookkeeping(db, job, job_run, now=now)


def _launch_job_run(
    db: Session,
    job: CronJobRecord,
    job_run: CronJobRunRecord,
    *,
    now: datetime,
    event_payload: str | None = None,
    script_runner: ScriptRunner | None = None,
) -> None:
    """Resolve owner/session, optionally run pre_script, and submit the platform Run."""
    from nexus_platform.runs.compatibility import create_run
    from nexus_platform.sessions.service import create_session

    job_id = job.id
    job_run_id = job_run.id
    pre_output: str | None = None
    if job.execution_mode in ('script_only', 'script_then_agent'):
        if script_runner is None or not job.pre_script:
            with db.begin():
                job_row = db.get(CronJobRecord, job_id)
                jr_row = db.get(CronJobRunRecord, job_run_id)
                _complete_script_only_run(db, job_row, jr_row, ok=False, output='script runner unavailable',
                                          error_code='script_runner_unavailable', now=now)
            return
        ok, stdout, err_code = script_runner(job, job_run, job.pre_script)
        if not ok or job.execution_mode == 'script_only':
            with db.begin():
                job_row = db.get(CronJobRecord, job_id)
                jr_row = db.get(CronJobRunRecord, job_run_id)
                _complete_script_only_run(db, job_row, jr_row, ok=ok, output=stdout, error_code=err_code, now=now)
            return
        if job.pre_script.get('skip_agent_on_empty') and not stdout.strip():
            with db.begin():
                job_row = db.get(CronJobRecord, job_id)
                jr_row = db.get(CronJobRunRecord, job_run_id)
                _complete_script_only_run(db, job_row, jr_row, ok=True, output='', error_code='', now=now)
            return
        pre_output = stdout

    try:
        with db.begin():
            job_row = db.get(CronJobRecord, job_id)
            principal = principal_for_user(db, job_row.owner_user_id)
            session_id = job_row.session_id
            session_mode = job_row.session_mode
            tenant_id = job_row.tenant_id
            agent_id = job_row.agent_id
            model_override = job_row.model_profile_id
            job_name = job_row.name
            tz_name = job_row.timezone

        if session_mode == 'per_run' or session_id is None:
            local_ts = _aware(now).astimezone(zone(tz_name)).strftime('%Y-%m-%d %H:%M')
            created_session = create_session(
                db, principal, tenant_id, agent_id=agent_id, title=f'[定时] {job_name} · {local_ts}', kind='automation'
            )
            session_id = created_session.id
            if session_mode == 'persistent':
                with db.begin():
                    db.get(CronJobRecord, job_id).session_id = session_id

        with db.begin():
            job_row = db.get(CronJobRecord, job_id)
            jr_row = db.get(CronJobRunRecord, job_run_id)
            message = _compose_run_message(db, job_row, jr_row, now=now, event_payload=event_payload,
                                           pre_script_output=pre_output)
            max_minutes = (job_row.limits or {}).get('max_duration_minutes', DEFAULT_MAX_DURATION_MINUTES)
            auto_ctx = {
                'job_id': str(job_row.id),
                'job_run_id': str(jr_row.id),
                'access_level': job_row.access_level,
                'max_duration_minutes': max_minutes,
                'stop_condition': job_row.stop_condition,
            }

        run, _ = create_run(
            db,
            principal,
            tenant_id,
            session_id,
            message=message,
            idempotency_key=f'cron:{job_id}:{job_run_id}',
            automation_context=auto_ctx,
            model_profile_id_override=model_override,
        )
        run_id = run.id
        model_profile_snapshot = run.config_snapshot.get('model_profile_id')
        # Drop cached identity-map state before linking: a worker may already have started or finished this Run.
        db.expire_all()
        with db.begin():
            job_row = db.get(CronJobRecord, job_id)
            jr_row = db.get(CronJobRunRecord, job_run_id)
            run_row = db.get(RunRecord, run_id)
            jr_row.session_id = session_id
            jr_row.run_id = run_id
            jr_row.effective_config = {
                'agent_id': str(agent_id),
                'model_profile_id': str(model_override) if model_override else model_profile_snapshot,
                'session_mode': session_mode,
                'access_level': job_row.access_level,
                'max_duration_minutes': max_minutes,
            }
            job_row.last_run_id = run_id
            job_row.last_run_at = now
            job_row.run_count += 1
            job_row.updated_at = now
            # Do not clobber status if the worker already claimed or finished this Run before linking committed.
            if jr_row.status == 'queued':
                job_row.last_run_status = 'queued'
                job_row.last_error = ''
            _reconcile_job_run(db, jr_row, run_row, now=now)
            if (
                jr_row.status == 'succeeded'
                and job_row.state == 'active'
                and job_row.max_runs is not None
                and job_row.run_count >= job_row.max_runs
            ):
                job_row.state = 'completed'
                job_row.next_run_at = None
    except PlatformError as error:
        reason = type(error).__name__
        db.expire_all()
        with db.begin():
            job_row = db.get(CronJobRecord, job_id)
            jr_row = db.get(CronJobRunRecord, job_run_id)
            jr_row.status = 'failed'
            jr_row.error_code = reason[:80]
            jr_row.error_detail = str(error)[:500]
            jr_row.finished_at = now
            job_row.last_run_status = 'failed'
            _suspend_job(db, job_row, reason=reason, now=now, job_run=jr_row)


def _apply_terminal_bookkeeping(db: Session, job: CronJobRecord, job_run: CronJobRunRecord, *, now: datetime) -> None:
    """Update ``cron_jobs`` counters, circuit breaker, notifications and deliveries inside caller's transaction."""
    job.last_run_status = job_run.status
    job.last_run_at = job_run.started_at or job_run.created_at
    job.updated_at = now
    if job_run.status == 'succeeded':
        job.last_success_at = now
        job.consecutive_failures = 0
        job.last_error = ''
        parsed = parse(job.rule, min_minutes=1)
        limit_reached = (job.max_runs is not None and job.run_count >= job.max_runs)
        end_reached = (job.end_at is not None and _aware(job.end_at) <= now)
        if parsed.kind == 'once' or limit_reached or end_reached:
            job.state = 'completed'
            job.next_run_at = None
        if job.notify_on_success:
            create_notification(
                db,
                tenant_id=job.tenant_id,
                user_id=job.owner_user_id,
                kind='automation.succeeded',
                title=f'自动任务「{job.name}」执行成功',
                body=(job_run.answer_summary or '')[:300],
                link=f'/platform/automations/{job.id}?run={job_run.id}',
                source_type='automation',
                source_id=str(job_run.id),
                now=now,
            )
        enqueue_deliveries(db, job, job_run, event_kind='completed', summary_text=job_run.answer_summary or '', now=now)
    elif job_run.status in ('failed', 'needs_attention'):
        job.consecutive_failures += 1
        job.last_error = (job_run.error_code or job_run.status)[:120]
        create_notification(
            db,
            tenant_id=job.tenant_id,
            user_id=job.owner_user_id,
            kind='automation.failed',
            title=f'自动任务「{job.name}」执行失败',
            body=(job_run.error_detail or job_run.error_code or job_run.status)[:300],
            link=f'/platform/automations/{job.id}?run={job_run.id}',
            source_type='automation',
            source_id=str(job_run.id),
            now=now,
        )
        enqueue_deliveries(
            db, job, job_run, event_kind='failed',
            summary_text=job_run.error_detail or job_run.error_code or job_run.status, now=now,
        )
        terminal_err = job_run.error_code in TERMINAL_CIRCUIT_ERRORS
        threshold_hit = job.max_consecutive_failures > 0 and job.consecutive_failures >= job.max_consecutive_failures
        if job.state == 'active' and (terminal_err or threshold_hit):
            reason = job_run.error_code if terminal_err else f'consecutive_failures:{job.consecutive_failures}'
            _suspend_job(db, job, reason=reason, now=now, job_run=job_run)


def _find_job_run_for_run(
    db: Session,
    run_id: UUID,
    run: RunRecord | None = None,
) -> CronJobRunRecord | None:
    """Resolve the ``cron_job_runs`` row for a platform Run, tolerating the launch-link window."""
    jr = db.scalar(select(CronJobRunRecord).where(CronJobRunRecord.run_id == run_id).limit(1))
    if jr is not None:
        return jr
    run_row = run if run is not None else db.get(RunRecord, run_id)
    if run_row is None:
        return None
    auto_meta = (run_row.config_snapshot or {}).get('automation')
    raw_job_run_id = auto_meta.get('job_run_id') if isinstance(auto_meta, dict) else None
    if not raw_job_run_id:
        return None
    try:
        jr = db.get(CronJobRunRecord, UUID(str(raw_job_run_id)))
    except ValueError:
        return None
    if jr is None or (jr.run_id is not None and jr.run_id != run_id):
        return None
    if jr.run_id is None:
        jr.run_id = run_id
    if jr.session_id is None:
        jr.session_id = run_row.session_id
    return jr


def _reconcile_job_run(
    db: Session,
    jr: CronJobRunRecord | None,
    run: RunRecord | None = None,
    *,
    now: datetime | None = None,
) -> None:
    """Advance a lagging active ledger row to match its linked platform Run."""
    if jr is None or jr.status not in ACTIVE_RUN_STATUSES or jr.run_id is None:
        return
    run_row = run if run is not None else db.get(RunRecord, jr.run_id)
    if run_row is None:
        return
    moment = now or utc_now()
    if run_row.status == 'running' and jr.status == 'queued':
        sync_run_started(db, run_row.id, now=run_row.started_at or moment)
    elif run_row.status in ('completed', 'failed', 'cancelled', 'interrupted'):
        sync_run_outcome(db, run_row, now=run_row.ended_at or moment)


def sync_run_started(db: Session, run_id: UUID, *, now: datetime | None = None) -> None:
    """Mark the linked ``cron_job_runs`` entry as ``running`` when the worker starts executing a Run."""
    now = now or utc_now()
    jr = _find_job_run_for_run(db, run_id)
    if jr is None or jr.status != 'queued':
        return
    jr.status = 'running'
    jr.started_at = jr.started_at or now
    job = db.get(CronJobRecord, jr.job_id)
    if job is not None:
        job.last_run_status = 'running'


def sync_run_outcome(db: Session, run: RunRecord, *, now: datetime | None = None) -> None:
    """Sync a terminal or unknown platform Run back to ``cron_job_runs``, ``cron_jobs``, notifications and deliveries."""
    now = now or utc_now()
    jr = _find_job_run_for_run(db, run.id, run=run)
    if jr is None or jr.status not in ACTIVE_RUN_STATUSES:
        return
    mapping = {
        'completed': 'succeeded',
        'failed': 'failed',
        'cancelled': 'cancelled',
        'interrupted': 'needs_attention',
    }
    target_status = mapping.get(run.status)
    if target_status is None:
        return
    jr.status = target_status
    jr.started_at = jr.started_at or run.started_at or jr.created_at
    jr.finished_at = run.ended_at or now
    jr.error_code = (run.error_code or '')[:80]
    jr.error_detail = (run.error_message or run.error_code or '')[:500]
    if target_status == 'succeeded':
        answer_row = db.scalar(select(MessageRecord).where(
            MessageRecord.session_id == run.session_id,
            MessageRecord.run_id == run.id,
            MessageRecord.role == 'assistant',
        ).order_by(MessageRecord.sequence.desc()).limit(1))
        if answer_row is not None and answer_row.content:
            jr.answer_summary = answer_row.content.strip()[:MAX_ANSWER_SUMMARY_CHARS]
    job = db.get(CronJobRecord, jr.job_id)
    if job is not None:
        _apply_terminal_bookkeeping(db, job, jr, now=now)


def mark_unknown_job_run(db: Session, run_id: UUID, *, now: datetime | None = None) -> None:
    """Mark an interrupted Run's ledger entry ``needs_attention`` during startup recovery."""
    now = now or utc_now()
    jr = _find_job_run_for_run(db, run_id)
    if jr is None or jr.status not in ACTIVE_RUN_STATUSES:
        return
    jr.status = 'needs_attention'
    jr.error_code = 'worker_lost'
    jr.error_detail = 'worker process restarted before run finished'
    jr.finished_at = now
    job = db.get(CronJobRecord, jr.job_id)
    if job is not None:
        _apply_terminal_bookkeeping(db, job, jr, now=now)


# ---------------------------------------------------------------- scheduler tick

def _drain_queued_job_runs(factory: sessionmaker, now: datetime, script_runner: ScriptRunner | None = None) -> int:
    """Launch queued ``overlap_policy='queue'`` ledger rows whose previous run has now finished."""
    launched = 0
    with factory() as db:
        waiting = db.scalars(select(CronJobRunRecord.id).where(
            CronJobRunRecord.status == 'queued',
            CronJobRunRecord.run_id.is_(None),
        ).order_by(CronJobRunRecord.created_at).limit(TICK_BATCH)).all()
    for jr_id in waiting:
        with factory() as db:
            with db.begin():
                jr = db.get(CronJobRunRecord, jr_id)
                if jr is None or jr.status != 'queued' or jr.run_id is not None:
                    continue
                job = db.get(CronJobRecord, jr.job_id)
                if job is None or job.state != 'active':
                    jr.status = 'skipped'
                    jr.error_code = 'job_not_active'
                    jr.finished_at = now
                    continue
                busy = db.scalar(select(CronJobRunRecord.id).where(
                    CronJobRunRecord.job_id == job.id,
                    CronJobRunRecord.id != jr.id,
                    CronJobRunRecord.status.in_(ACTIVE_RUN_STATUSES),
                ).limit(1))
                if busy is not None:
                    continue
                # Detach read copies before launching.
                job_copy, jr_copy = job, jr
            _launch_job_run(db, job_copy, jr_copy, now=now, script_runner=script_runner)
            launched += 1
    return launched


def prune_old_runs(db: Session, job_id: UUID, *, keep: int = DEFAULT_RETENTION_RUNS) -> int:
    """Retain at most ``keep`` newest ledger rows per job; removes stale ``per_run`` sessions."""
    ids_to_keep = db.scalars(select(CronJobRunRecord.id).where(
        CronJobRunRecord.job_id == job_id
    ).order_by(CronJobRunRecord.created_at.desc()).limit(keep)).all()
    if len(ids_to_keep) < keep:
        return 0
    stale = db.scalars(select(CronJobRunRecord).where(
        CronJobRunRecord.job_id == job_id,
        CronJobRunRecord.id.notin_(ids_to_keep),
        CronJobRunRecord.status.notin_(ACTIVE_RUN_STATUSES),
    )).all()
    if not stale:
        return 0
    job = db.get(CronJobRecord, job_id)
    fixed_sid = job.session_id if job else None
    stale_ids = [row.id for row in stale]
    stale_sids = [row.session_id for row in stale if row.session_id and row.session_id != fixed_sid]
    db.execute(delete(CronJobRunRecord).where(CronJobRunRecord.id.in_(stale_ids)))
    if stale_sids:
        db.execute(delete(SessionRecord).where(SessionRecord.id.in_(stale_sids), SessionRecord.kind == 'automation'))
    return len(stale_ids)


def fire_due(factory: sessionmaker, now: datetime | None = None, *, script_runner: ScriptRunner | None = None) -> int:
    """Process due active schedules with CAS advancement, misfire/overlap policies, and queue drain."""
    now = _aware(now) or utc_now()
    handled = 0
    with factory() as db:
        due = db.execute(select(CronJobRecord.id, CronJobRecord.next_run_at, CronJobRecord.version).where(
            CronJobRecord.state == 'active',
            CronJobRecord.next_run_at.is_not(None),
            CronJobRecord.next_run_at <= now,
        ).order_by(CronJobRecord.next_run_at).limit(TICK_BATCH)).all()

    for job_id, scheduled_raw, version in due:
        scheduled = _aware(scheduled_raw)
        should_launch = False
        job_copy = None
        jr_copy = None
        with factory() as db:
            with db.begin():
                job = db.get(CronJobRecord, job_id)
                if job is None or job.state != 'active' or job.version != version:
                    continue
                parsed = parse(job.rule, min_minutes=1)
                tz = zone(job.timezone)

                # Lifecycle end check (end_at or max_runs).
                if (job.end_at is not None and _aware(job.end_at) <= now) or (
                    job.max_runs is not None and job.run_count >= job.max_runs
                ):
                    claimed = db.execute(update(CronJobRecord).where(
                        CronJobRecord.id == job_id, CronJobRecord.version == version, CronJobRecord.state == 'active'
                    ).values(state='completed', next_run_at=None, version=version + 1, updated_at=now)).rowcount
                    if claimed:
                        handled += 1
                    continue

                following = None if parsed.kind == 'once' else next_after(parsed, tz, now)
                if following is not None and job.end_at is not None and following > _aware(job.end_at):
                    following = None

                # Active hours skip_run check.
                if job.active_hours and job.active_hours.get('policy') == 'skip_run':
                    if not is_within_active_hours(job.active_hours, now, job.timezone):
                        claimed = db.execute(update(CronJobRecord).where(
                            CronJobRecord.id == job_id, CronJobRecord.version == version, CronJobRecord.state == 'active'
                        ).values(next_run_at=following, version=version + 1, updated_at=now)).rowcount
                        if claimed:
                            handled += 1
                        continue

                # Misfire check.
                delay_seconds = (now - scheduled).total_seconds()
                grace = misfire_grace_seconds(parsed, tz, now)
                is_misfire = delay_seconds > grace
                if is_misfire and job.misfire_policy == 'skip':
                    new_state = 'completed' if parsed.kind == 'once' else 'active'
                    reason = 'misfired' if parsed.kind == 'once' else job.paused_reason
                    claimed = db.execute(update(CronJobRecord).where(
                        CronJobRecord.id == job_id, CronJobRecord.version == version, CronJobRecord.state == 'active'
                    ).values(
                        state=new_state, next_run_at=following, paused_reason=reason,
                        version=version + 1, updated_at=now,
                    )).rowcount
                    if claimed:
                        handled += 1
                    continue

                trigger_kind = 'misfire' if is_misfire else 'schedule'
                claimed = db.execute(update(CronJobRecord).where(
                    CronJobRecord.id == job_id, CronJobRecord.version == version, CronJobRecord.state == 'active'
                ).values(next_run_at=following, version=version + 1, updated_at=now)).rowcount
                if not claimed:
                    continue

                # Overlap check against active ledger rows.
                active_rows = db.scalars(select(CronJobRunRecord).where(
                    CronJobRunRecord.job_id == job_id,
                    CronJobRunRecord.status.in_(ACTIVE_RUN_STATUSES),
                )).all()
                has_active = bool(active_rows)
                has_waiting_queue = any(r.status == 'queued' and r.run_id is None for r in active_rows)

                jr = CronJobRunRecord(
                    id=new_id(),
                    job_id=job.id,
                    tenant_id=job.tenant_id,
                    owner_user_id=job.owner_user_id,
                    scheduled_at=scheduled,
                    trigger_kind=trigger_kind,
                    status='queued',
                    session_id=None,
                    run_id=None,
                    effective_config={},
                    answer_summary='',
                    error_code='',
                    error_detail='',
                    started_at=None,
                    finished_at=None,
                    created_at=now,
                )
                if has_active and job.overlap_policy == 'skip':
                    jr.status = 'skipped'
                    jr.error_code = 'overlap_skipped'
                    jr.error_detail = 'previous run is still active'
                    jr.finished_at = now
                elif has_active and has_waiting_queue:
                    jr.status = 'skipped'
                    jr.error_code = 'overlap_queue_full'
                    jr.error_detail = 'already one queued run waiting'
                    jr.finished_at = now
                elif not has_active:
                    should_launch = True

                db.add(jr)
                try:
                    db.flush()
                except IntegrityError:
                    db.rollback()
                    continue
                job_copy, jr_copy = job, jr
                prune_old_runs(db, job.id)

            if should_launch and job_copy is not None and jr_copy is not None:
                _launch_job_run(db, job_copy, jr_copy, now=now, script_runner=script_runner)
        handled += 1

    handled += _drain_queued_job_runs(factory, now, script_runner=script_runner)
    return handled


def trigger_event_job(
    db: Session,
    tenant_id: UUID,
    job_id: UUID,
    *,
    event_payload: str,
    scheduled_at: datetime | None = None,
    script_runner: ScriptRunner | None = None,
) -> dict[str, Any] | None:
    """Phase 3: create and launch an event-triggered run for an active automation."""
    now = _aware(scheduled_at) or utc_now()
    with db.begin():
        job = db.get(CronJobRecord, job_id)
        if job is None or job.tenant_id != tenant_id or job.state != 'active':
            return None
        active_rows = db.scalars(select(CronJobRunRecord).where(
            CronJobRunRecord.job_id == job_id,
            CronJobRunRecord.status.in_(ACTIVE_RUN_STATUSES),
        )).all()
        jr = CronJobRunRecord(
            id=new_id(),
            job_id=job.id,
            tenant_id=job.tenant_id,
            owner_user_id=job.owner_user_id,
            scheduled_at=now,
            trigger_kind='event',
            status='queued',
            created_at=now,
        )
        should_launch = True
        if active_rows and job.overlap_policy == 'skip':
            jr.status = 'skipped'
            jr.error_code = 'overlap_skipped'
            jr.error_detail = 'previous run is still active'
            jr.finished_at = now
            should_launch = False
        elif active_rows:
            should_launch = False
        db.add(jr)
        db.flush()
        job_copy, jr_copy = job, jr
        jr_id = jr.id
    if should_launch:
        _launch_job_run(db, job_copy, jr_copy, now=now, event_payload=event_payload, script_runner=script_runner)
    db.expire_all()
    with db.begin():
        refreshed = db.get(CronJobRunRecord, jr_id)
        return _serialize_job_run(refreshed) if refreshed else None


# ---------------------------------------------------------------- REST support

def list_jobs_detailed(db: Session, principal: Principal, tenant_id: UUID, scope: str = 'mine') -> list[dict[str, Any]]:
    if scope not in ('mine', 'all'):
        raise ScheduleError('schedule_invalid', 'scope must be mine or all')
    with db.begin():
        user_id = _member(db, principal, tenant_id)
        query = select(CronJobRecord).where(CronJobRecord.tenant_id == tenant_id)
        if scope == 'all':
            if not is_space_manager(db, tenant_id, user_id):
                raise ScheduleError('schedule_forbidden', "only a space owner or admin can list everyone's tasks")
        else:
            query = query.where(CronJobRecord.owner_user_id == user_id)
        return [_detail(db, job) for job in db.scalars(query.order_by(CronJobRecord.created_at)).all()]


def get_job(db: Session, principal: Principal, tenant_id: UUID, job_id: str) -> dict[str, Any]:
    with db.begin():
        user_id = _member(db, principal, tenant_id)
        return _detail(db, _owned(db, user_id, tenant_id, job_id, manager_may_see=True))


def get_job_by_session(db: Session, principal: Principal, tenant_id: UUID, session_id: str) -> dict[str, Any]:
    try:
        sid = UUID(session_id)
    except ValueError:
        raise ScheduleError('schedule_not_found', 'no such scheduled task') from None
    with db.begin():
        user_id = _member(db, principal, tenant_id)
        job = db.scalar(select(CronJobRecord).where(
            CronJobRecord.tenant_id == tenant_id, CronJobRecord.session_id == sid
        ).limit(1))
        if job is None:
            jr = db.scalar(select(CronJobRunRecord).where(
                CronJobRunRecord.tenant_id == tenant_id, CronJobRunRecord.session_id == sid
            ).limit(1))
            if jr is not None:
                job = db.get(CronJobRecord, jr.job_id)
        if job is None:
            raise ScheduleError('schedule_not_found', 'no such scheduled task')
        if job.owner_user_id != user_id and not is_space_manager(db, tenant_id, user_id):
            raise ScheduleError('schedule_not_found', 'no such scheduled task')
        return _detail(db, job)


def create_job_for_agent(
    db: Session,
    principal: Principal,
    tenant_id: UUID,
    *,
    agent_id: UUID,
    name: str,
    prompt: str,
    rule: dict,
    timezone_name: str,
    **extra,
) -> dict[str, Any]:
    created = create_job(
        db, principal, tenant_id, agent_id=agent_id, name=name, prompt=prompt,
        rule=rule, timezone_name=timezone_name, **extra,
    )
    with db.begin():
        return _detail(db, db.get(CronJobRecord, UUID(created['id'])))


def update_job(
    db: Session,
    principal: Principal,
    tenant_id: UUID,
    job_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    prompt: str | None = None,
    rule: dict | None = None,
    timezone_name: str | None = None,
    model_profile_id: UUID | None = None,
    clear_model_profile: bool = False,
    session_mode: str | None = None,
    carry_last_result: bool | None = None,
    misfire_policy: str | None = None,
    overlap_policy: str | None = None,
    access_level: str | None = None,
    limits: dict[str, Any] | None = None,
    max_runs: int | None = None,
    clear_max_runs: bool = False,
    end_at: datetime | str | None = None,
    clear_end_at: bool = False,
    max_consecutive_failures: int | None = None,
    notify_on_success: bool | None = None,
    active_hours: dict[str, Any] | None = None,
    clear_active_hours: bool = False,
    delivery_config: dict[str, Any] | None = None,
    stop_condition: str | None = None,
    clear_stop_condition: bool = False,
    execution_mode: str | None = None,
    pre_script: dict[str, Any] | None = None,
    context_from_job_id: UUID | str | None = None,
    clear_context_from: bool = False,
    trigger_mode: str | None = None,
) -> dict[str, Any]:
    """Update an owned automation. Recomputes ``next_run_at`` when timing changes."""
    if name is not None:
        name = name.strip()
        if not name or len(name) > 120:
            raise ScheduleError('schedule_name_invalid', 'a name of up to 120 characters is required')
    if description is not None:
        description = description.strip()
        if len(description) > MAX_DESCRIPTION_CHARS:
            raise ScheduleError('schedule_invalid', f'description must be at most {MAX_DESCRIPTION_CHARS} characters')
    if prompt is not None:
        prompt = prompt.strip()
        if len(prompt) > MAX_PROMPT_CHARS:
            raise ScheduleError('schedule_prompt_invalid', f'the prompt must be 1-{MAX_PROMPT_CHARS} characters')
        if prompt:
            _scan(prompt)
    parsed_rule = parse(rule) if rule is not None else None
    if timezone_name is not None:
        zone(timezone_name)
    if session_mode is not None and session_mode not in VALID_SESSION_MODES:
        raise ScheduleError('schedule_invalid', 'session_mode must be per_run or persistent')
    if misfire_policy is not None and misfire_policy not in VALID_MISFIRE_POLICIES:
        raise ScheduleError('schedule_invalid', 'misfire_policy must be skip or run_once')
    if overlap_policy is not None and overlap_policy not in VALID_OVERLAP_POLICIES:
        raise ScheduleError('schedule_invalid', 'overlap_policy must be skip or queue')
    if access_level is not None and access_level not in VALID_ACCESS_LEVELS:
        raise ScheduleError('schedule_invalid', 'access_level must be read_only or auto_write')
    if execution_mode is not None and execution_mode not in VALID_EXECUTION_MODES:
        raise ScheduleError('schedule_invalid', 'invalid execution_mode')
    if trigger_mode is not None and trigger_mode not in VALID_TRIGGER_MODES:
        raise ScheduleError('schedule_invalid', 'invalid trigger_mode')
    cleaned_limits = _validate_limits(limits) if limits is not None else None
    cleaned_end_at = _validate_end_at(end_at) if end_at is not None else None
    cleaned_active_hours = parse_active_hours(active_hours) if active_hours is not None else None
    cleaned_delivery = validate_delivery_config(delivery_config) if delivery_config is not None else None
    cleaned_stop = _validate_stop_condition(stop_condition) if stop_condition is not None else None
    if max_runs is not None and (isinstance(max_runs, bool) or not isinstance(max_runs, int) or max_runs < 1):
        raise ScheduleError('schedule_invalid', 'max_runs must be >= 1')
    if max_consecutive_failures is not None and (
        isinstance(max_consecutive_failures, bool) or not isinstance(max_consecutive_failures, int) or not 0 <= max_consecutive_failures <= 20
    ):
        raise ScheduleError('schedule_invalid', 'max_consecutive_failures must be 0-20')

    parsed_ctx_job: UUID | None = None
    if context_from_job_id is not None:
        try:
            parsed_ctx_job = context_from_job_id if isinstance(context_from_job_id, UUID) else UUID(str(context_from_job_id))
        except ValueError:
            raise ScheduleError('schedule_context_invalid', 'context_from_job_id is not a valid UUID') from None

    now = utc_now()
    changed_fields: list[str] = []
    with db.begin():
        user_id = _member(db, principal, tenant_id)
        job = _owned(db, user_id, tenant_id, job_id)
        effective_exec = execution_mode or job.execution_mode
        if prompt is not None and not prompt and effective_exec != 'script_only':
            raise ScheduleError('schedule_prompt_invalid', f'the prompt must be 1-{MAX_PROMPT_CHARS} characters')
        if execution_mode is not None or pre_script is not None:
            script_src = pre_script if pre_script is not None else job.pre_script
            job.pre_script = _validate_pre_script(script_src, effective_exec)
            job.execution_mode = effective_exec
            changed_fields.append('execution_mode')
        if name is not None:
            job.name = name
            changed_fields.append('name')
        if description is not None:
            job.description = description
            changed_fields.append('description')
        if prompt is not None:
            job.prompt = prompt
            changed_fields.append('prompt')
        if clear_model_profile:
            job.model_profile_id = None
            changed_fields.append('model_profile_id')
        elif model_profile_id is not None:
            from nexus_platform.models.provider_settings import authorize_model
            authorize_model(db, tenant_id, user_id, model_profile_id)
            job.model_profile_id = model_profile_id
            changed_fields.append('model_profile_id')
        if session_mode is not None:
            job.session_mode = session_mode
            if session_mode == 'persistent':
                job.carry_last_result = False
            changed_fields.append('session_mode')
        if carry_last_result is not None:
            job.carry_last_result = bool(carry_last_result) if job.session_mode == 'per_run' else False
            changed_fields.append('carry_last_result')
        if misfire_policy is not None:
            job.misfire_policy = misfire_policy
            changed_fields.append('misfire_policy')
        if overlap_policy is not None:
            job.overlap_policy = overlap_policy
            changed_fields.append('overlap_policy')
        if access_level is not None:
            job.access_level = access_level
            changed_fields.append('access_level')
        if cleaned_limits is not None:
            job.limits = cleaned_limits
            changed_fields.append('limits')
        if clear_max_runs:
            job.max_runs = None
            changed_fields.append('max_runs')
        elif max_runs is not None:
            job.max_runs = max_runs
            changed_fields.append('max_runs')
        if clear_end_at:
            job.end_at = None
            changed_fields.append('end_at')
        elif cleaned_end_at is not None:
            job.end_at = cleaned_end_at
            changed_fields.append('end_at')
        if max_consecutive_failures is not None:
            job.max_consecutive_failures = max_consecutive_failures
            changed_fields.append('max_consecutive_failures')
        if notify_on_success is not None:
            job.notify_on_success = bool(notify_on_success)
            changed_fields.append('notify_on_success')
        if clear_active_hours:
            job.active_hours = None
            changed_fields.append('active_hours')
        elif active_hours is not None:
            job.active_hours = cleaned_active_hours
            changed_fields.append('active_hours')
        if cleaned_delivery is not None:
            job.delivery_config = cleaned_delivery
            changed_fields.append('delivery_config')
        if clear_stop_condition:
            job.stop_condition = None
            changed_fields.append('stop_condition')
        elif stop_condition is not None:
            job.stop_condition = cleaned_stop
            changed_fields.append('stop_condition')
        if clear_context_from:
            job.context_from_job_id = None
            changed_fields.append('context_from_job_id')
        elif parsed_ctx_job is not None:
            _check_context_from_cycle(db, tenant_id, user_id, job.id, parsed_ctx_job)
            job.context_from_job_id = parsed_ctx_job
            changed_fields.append('context_from_job_id')
        if trigger_mode is not None:
            job.trigger_mode = trigger_mode
            changed_fields.append('trigger_mode')

        timing = parsed_rule is not None or (timezone_name is not None and timezone_name != job.timezone) or trigger_mode is not None
        if parsed_rule is not None:
            job.rule = parsed_rule.as_dict()
            changed_fields.append('rule')
        if timezone_name is not None:
            job.timezone = timezone_name
            changed_fields.append('timezone')
        if timing and job.state == 'active':
            if job.trigger_mode == 'event':
                job.next_run_at = None
            else:
                nxt = next_after(parse(job.rule, min_minutes=1), zone(job.timezone), now)
                if nxt is None:
                    raise ScheduleError('schedule_invalid', 'the scheduled time must be in the future')
                job.next_run_at = nxt
        job.version += 1
        job.updated_at = now
        audit(db, tenant_id, user_id, 'schedule.updated', 'cron_job', job_id, {'fields': changed_fields})
        return _detail(db, job)


def run_now(
    db: Session,
    principal: Principal,
    tenant_id: UUID,
    job_id: str,
    now: datetime | None = None,
    *,
    script_runner: ScriptRunner | None = None,
) -> dict[str, Any]:
    """Start one run of an owned task right away; the schedule cursor is untouched."""
    now = _aware(now) or utc_now()
    with db.begin():
        user_id = _member(db, principal, tenant_id)
        job = _owned(db, user_id, tenant_id, job_id)
        last = _aware(job.last_run_at)
        if last is not None and (now - last).total_seconds() < RUN_NOW_MIN_SECONDS:
            raise ScheduleError('schedule_run_too_soon', f'wait {RUN_NOW_MIN_SECONDS} seconds between runs')
        jr = CronJobRunRecord(
            id=new_id(),
            job_id=job.id,
            tenant_id=job.tenant_id,
            owner_user_id=job.owner_user_id,
            scheduled_at=now,
            trigger_kind='manual',
            status='queued',
            created_at=now,
        )
        db.add(jr)
        db.flush()
        job_copy, jr_copy = job, jr
        jr_id = jr.id

    _launch_job_run(db, job_copy, jr_copy, now=now, script_runner=script_runner)
    db.expire_all()
    with db.begin():
        job = db.get(CronJobRecord, UUID(job_id))
        jr = db.get(CronJobRunRecord, jr_id)
        audit(db, tenant_id, user_id, 'schedule.run_now', 'cron_job', job_id,
              {'job_run_id': str(jr.id), 'run_id': str(jr.run_id) if jr.run_id else None})
        return _detail(db, job) | {'triggered_run': _serialize_job_run(jr)}


def list_runs_paged(
    db: Session,
    principal: Principal,
    tenant_id: UUID,
    job_id: str,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """Ledger runs of a task, newest first. Falls back to legacy session runs when ledger is empty."""
    limit = max(1, min(int(limit), RUNS_MAX))
    offset = max(0, int(offset))
    with db.begin():
        user_id = _member(db, principal, tenant_id)
        job = _owned(db, user_id, tenant_id, job_id, manager_may_see=True)
        total = int(db.scalar(select(func.count(CronJobRunRecord.id)).where(
            CronJobRunRecord.job_id == job.id, CronJobRunRecord.tenant_id == tenant_id
        )) or 0)
        if total > 0:
            rows = db.scalars(select(CronJobRunRecord).where(
                CronJobRunRecord.job_id == job.id, CronJobRunRecord.tenant_id == tenant_id
            ).order_by(CronJobRunRecord.created_at.desc()).offset(offset).limit(limit)).all()
            run_ids = [r.run_id for r in rows if r.run_id is not None]
            run_map: dict[UUID, RunRecord] = {}
            if run_ids:
                for run_row in db.scalars(select(RunRecord).where(RunRecord.id.in_(run_ids))):
                    run_map[run_row.id] = run_row
            items = []
            for row in rows:
                linked = run_map.get(row.run_id) if row.run_id is not None else None
                _reconcile_job_run(db, row, linked)
                item = _serialize_job_run(row)
                if linked is not None:
                    item['cancel_requested'] = linked.cancel_requested_at is not None
                items.append(item)
            return items, total
        # Legacy fallback for pre-migration persistent sessions with no ledger rows.
        if job.session_id is None:
            return [], 0
        legacy_total = int(db.scalar(select(func.count(RunRecord.id)).where(
            RunRecord.session_id == job.session_id, RunRecord.tenant_id == tenant_id
        )) or 0)
        rows = db.scalars(select(RunRecord).where(
            RunRecord.session_id == job.session_id, RunRecord.tenant_id == tenant_id
        ).order_by(RunRecord.created_at.desc()).offset(offset).limit(limit)).all()
        legacy_items = [{
            'id': str(run.id),
            'job_id': str(job.id),
            'scheduled_at': run.created_at.isoformat(),
            'trigger_kind': 'schedule',
            'status': run.status,
            'created_at': run.created_at.isoformat(),
            'started_at': run.started_at.isoformat() if run.started_at else None,
            'ended_at': run.ended_at.isoformat() if run.ended_at else None,
            'finished_at': run.ended_at.isoformat() if run.ended_at else None,
            'error_code': run.error_code or '',
            'error': run.error_code or '',
            'answer': '',
            'session_id': str(job.session_id),
            'run_id': str(run.id),
            'cancel_requested': run.cancel_requested_at is not None,
        } for run in rows]
        return legacy_items, legacy_total


def list_runs(
    db: Session,
    principal: Principal,
    tenant_id: UUID,
    job_id: str,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Ledger runs of a task, newest first (compatibility list return)."""
    items, _ = list_runs_paged(db, principal, tenant_id, job_id, limit=limit, offset=0)
    return items


def get_job_run(db: Session, principal: Principal, tenant_id: UUID, job_id: str, job_run_id: str) -> dict[str, Any]:
    try:
        parsed_id = UUID(job_run_id)
    except ValueError:
        raise ScheduleError('schedule_run_not_found', 'no such scheduled run') from None
    with db.begin():
        user_id = _member(db, principal, tenant_id)
        job = _owned(db, user_id, tenant_id, job_id, manager_may_see=True)
        row = db.get(CronJobRunRecord, parsed_id)
        if row is None or row.job_id != job.id:
            raise ScheduleError('schedule_run_not_found', 'no such scheduled run')
        _reconcile_job_run(db, row)
        return _serialize_job_run(row)


def cancel_job_run(db: Session, principal: Principal, tenant_id: UUID, job_run_id: str) -> dict[str, Any]:
    """Cancel a queued/running ledger entry (and forward cancellation to its linked platform Run)."""
    from nexus_platform.runs.compatibility import request_cancel
    try:
        parsed_id = UUID(job_run_id)
    except ValueError:
        raise ScheduleError('schedule_run_not_found', 'no such scheduled run') from None
    now = utc_now()
    linked_run_id: UUID | None = None
    with db.begin():
        user_id = _member(db, principal, tenant_id)
        row = db.get(CronJobRunRecord, parsed_id)
        if row is None or row.tenant_id != tenant_id:
            raise ScheduleError('schedule_run_not_found', 'no such scheduled run')
        job = _owned(db, user_id, tenant_id, str(row.job_id), manager_may_see=True)
        cancel_principal = principal if job.owner_user_id == user_id else principal_for_user(db, job.owner_user_id)
        if row.run_id is not None:
            linked_run_id = row.run_id
        elif row.status == 'queued':
            row.status = 'cancelled'
            row.finished_at = now
            return _serialize_job_run(row)
        else:
            return _serialize_job_run(row)
    if linked_run_id is not None:
        request_cancel(db, cancel_principal, tenant_id, linked_run_id)
    db.expire_all()
    with db.begin():
        refreshed = db.get(CronJobRunRecord, parsed_id)
        _reconcile_job_run(db, refreshed)
        return _serialize_job_run(refreshed) | {'cancel_requested': True}


def list_run_deliveries(db: Session, principal: Principal, tenant_id: UUID, job_id: str, job_run_id: str) -> list[dict[str, Any]]:
    try:
        parsed_id = UUID(job_run_id)
    except ValueError:
        raise ScheduleError('schedule_run_not_found', 'no such scheduled run') from None
    with db.begin():
        user_id = _member(db, principal, tenant_id)
        job = _owned(db, user_id, tenant_id, job_id, manager_may_see=True)
        jr = db.get(CronJobRunRecord, parsed_id)
        if jr is None or jr.job_id != job.id:
            raise ScheduleError('schedule_run_not_found', 'no such scheduled run')
        rows = db.scalars(select(AutomationDeliveryRecord).where(
            AutomationDeliveryRecord.job_run_id == jr.id
        ).order_by(AutomationDeliveryRecord.created_at)).all()
        return [serialize_delivery(row) for row in rows]


def preview(rule: dict, timezone_name: str, count: int = 3, now: datetime | None = None) -> list[str]:
    """Next fire times of a rule in UTC (ISO strings), without writing anything."""
    parsed, tz = parse(rule), zone(timezone_name)
    moment, times = _aware(now) or utc_now(), []
    for _ in range(max(1, min(int(count), PREVIEW_MAX))):
        nxt = next_after(parsed, tz, moment)
        if nxt is None:
            break
        times.append(nxt.isoformat())
        moment = nxt
    return times

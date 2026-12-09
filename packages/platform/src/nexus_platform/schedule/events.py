"""Two-stage external event trigger rules & inbox (openspec 2026-12-09-automation-platform, phase 3).

Stage 1 (zero LLM tokens):
- HMAC-SHA256 verification for inbound webhooks;
- External event ID deduplication (unique constraint on ``automation_event_inbox``);
- Cooldown window per rule;
- Declarative JSON filter evaluation (no ``eval``).

Stage 2 (agent judgement):
- Passing events create a ``cron_job_runs(trigger_kind='event')`` and submit a Run with escaped ``{{event_payload}}``.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nexus_core.platform import Principal, new_id, utc_now
from nexus_platform.authz.audit import audit
from nexus_platform.persistence.models.schedule import (
    AutomationEventInboxRecord,
    AutomationEventRuleRecord,
    CronJobRecord,
)
from .rules import ScheduleError

VALID_SOURCE_KINDS = frozenset({'webhook', 'kb_sync', 'market_alert', 'internal'})
VALID_OPS = frozenset({'eq', 'ne', 'in', 'contains', 'gt', 'gte', 'lt', 'lte', 'exists', 'regex'})
MAX_RULES_PER_JOB = 10
MAX_CONDITIONS = 32
MAX_PAYLOAD_CHARS = 8000


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode('utf-8')).hexdigest()


def _seal_secret(secret: str) -> str | None:
    try:
        from nexus_platform.models.crypto import encrypt_secret
        return encrypt_secret(secret)
    except Exception:
        return None


def _unseal_secret(ciphertext: str | None) -> str | None:
    if not ciphertext:
        return None
    try:
        from nexus_platform.models.crypto import decrypt_secret
        return decrypt_secret(ciphertext)
    except Exception:
        return None


def validate_filter_expr(expr: object) -> dict[str, Any]:
    """Validate declarative filter JSON: ``{}`` (match all) or ``{all|any: [{field, op, value}]}``."""
    if expr is None or expr == {}:
        return {}
    if not isinstance(expr, dict):
        raise ScheduleError('event_filter_invalid', 'filter_expr must be an object')
    mode_keys = [k for k in ('all', 'any') if k in expr]
    if len(mode_keys) != 1 or set(expr.keys()) - {'all', 'any'}:
        raise ScheduleError('event_filter_invalid', 'filter_expr must contain either "all" or "any"')
    conditions = expr[mode_keys[0]]
    if not isinstance(conditions, list) or len(conditions) > MAX_CONDITIONS:
        raise ScheduleError('event_filter_invalid', f'filter conditions must be a list of at most {MAX_CONDITIONS} items')
    cleaned: list[dict[str, Any]] = []
    for cond in conditions:
        if not isinstance(cond, dict):
            raise ScheduleError('event_filter_invalid', 'each condition must be an object')
        field = str(cond.get('field') or '').strip()
        op = str(cond.get('op') or '').strip()
        if not field or len(field) > 120:
            raise ScheduleError('event_filter_invalid', 'condition field must be 1-120 chars')
        if op not in VALID_OPS:
            raise ScheduleError('event_filter_invalid', f'unsupported operator: {op}')
        value = cond.get('value')
        if op == 'regex':
            if not isinstance(value, str) or len(value) > 200:
                raise ScheduleError('event_filter_invalid', 'regex value must be a string up to 200 chars')
            try:
                re.compile(value)
            except re.error as exc:
                raise ScheduleError('event_filter_invalid', f'invalid regex: {exc}') from None
        cleaned.append({'field': field, 'op': op, 'value': value})
    return {mode_keys[0]: cleaned}


def _resolve_field(payload: dict[str, Any], path: str) -> tuple[bool, Any]:
    current: Any = payload
    for segment in path.split('.'):
        if isinstance(current, dict) and segment in current:
            current = current[segment]
        else:
            return False, None
    return True, current


def _match_condition(payload: dict[str, Any], cond: dict[str, Any]) -> bool:
    exists, actual = _resolve_field(payload, cond['field'])
    op = cond['op']
    expected = cond.get('value')
    if op == 'exists':
        return exists is bool(expected if expected is not None else True)
    if not exists:
        return False
    if op == 'eq':
        return actual == expected
    if op == 'ne':
        return actual != expected
    if op == 'in':
        return isinstance(expected, list) and actual in expected
    if op == 'contains':
        if isinstance(actual, str) and isinstance(expected, str):
            return expected in actual
        if isinstance(actual, list):
            return expected in actual
        return False
    if op in ('gt', 'gte', 'lt', 'lte'):
        try:
            a, b = float(actual), float(expected)
        except (TypeError, ValueError):
            return False
        return (a > b) if op == 'gt' else (a >= b) if op == 'gte' else (a < b) if op == 'lt' else (a <= b)
    if op == 'regex':
        return isinstance(actual, str) and re.search(str(expected), actual) is not None
    return False


def matches_filter(filter_expr: dict[str, Any] | None, payload: dict[str, Any]) -> bool:
    """Evaluate a validated declarative filter against an event payload."""
    if not filter_expr:
        return True
    if 'all' in filter_expr:
        return all(_match_condition(payload, c) for c in filter_expr['all'])
    if 'any' in filter_expr:
        conds = filter_expr['any']
        return True if not conds else any(_match_condition(payload, c) for c in conds)
    return True


def verify_webhook_signature(rule: AutomationEventRuleRecord, raw_body: bytes, signature_header: str) -> bool:
    """Verify either ``sha256=<hmac>`` (using sealed secret) or raw bearer secret hash fallback."""
    provided = (signature_header or '').strip()
    if not provided:
        return False
    secret = _unseal_secret(rule.secret_ciphertext)
    if secret:
        expected_hex = hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()
        candidate = provided[7:] if provided.startswith('sha256=') else provided
        return hmac.compare_digest(candidate, expected_hex)
    if rule.secret_hash:
        candidate = provided[7:] if provided.startswith('Bearer ') else provided
        return hmac.compare_digest(_hash_secret(candidate), rule.secret_hash)
    return False


def serialize_rule(row: AutomationEventRuleRecord, *, secret_once: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        'id': str(row.id),
        'job_id': str(row.job_id),
        'name': row.name,
        'source_kind': row.source_kind,
        'filter_expr': row.filter_expr or {},
        'dedupe_window_seconds': row.dedupe_window_seconds,
        'cooldown_seconds': row.cooldown_seconds,
        'enabled': row.enabled,
        'last_triggered_at': row.last_triggered_at.isoformat() if row.last_triggered_at else None,
        'created_at': row.created_at.isoformat(),
    }
    if row.source_kind == 'webhook':
        out['webhook_path'] = f'/api/v1/webhooks/automations/{row.id}'
    if secret_once is not None:
        out['webhook_secret'] = secret_once
    return out


def create_event_rule(
    db: Session,
    principal: Principal,
    tenant_id: UUID,
    job_id: str,
    *,
    name: str,
    source_kind: str,
    filter_expr: dict[str, Any] | None = None,
    dedupe_window_seconds: int = 300,
    cooldown_seconds: int = 60,
) -> dict[str, Any]:
    from .service import _member, _owned
    name = name.strip()
    if not name or len(name) > 120:
        raise ScheduleError('event_rule_invalid', 'rule name must be 1-120 chars')
    if source_kind not in VALID_SOURCE_KINDS:
        raise ScheduleError('event_rule_invalid', f'source_kind must be one of {sorted(VALID_SOURCE_KINDS)}')
    cleaned_filter = validate_filter_expr(filter_expr)
    if not (0 <= dedupe_window_seconds <= 86400) or not (0 <= cooldown_seconds <= 86400):
        raise ScheduleError('event_rule_invalid', 'dedupe/cooldown must be 0-86400 seconds')
    secret_once: str | None = None
    secret_hash: str | None = None
    secret_ciphertext: str | None = None
    if source_kind == 'webhook':
        secret_once = secrets.token_urlsafe(32)
        secret_hash = _hash_secret(secret_once)
        secret_ciphertext = _seal_secret(secret_once)
    with db.begin():
        user_id = _member(db, principal, tenant_id)
        job = _owned(db, user_id, tenant_id, job_id)
        count = len(db.scalars(select(AutomationEventRuleRecord.id).where(AutomationEventRuleRecord.job_id == job.id)).all())
        if count >= MAX_RULES_PER_JOB:
            raise ScheduleError('event_rule_limit_reached', f'at most {MAX_RULES_PER_JOB} event rules per automation')
        row = AutomationEventRuleRecord(
            id=new_id(),
            job_id=job.id,
            tenant_id=tenant_id,
            name=name,
            source_kind=source_kind,
            filter_expr=cleaned_filter,
            dedupe_window_seconds=dedupe_window_seconds,
            cooldown_seconds=cooldown_seconds,
            enabled=True,
            secret_hash=secret_hash,
            secret_ciphertext=secret_ciphertext,
            last_triggered_at=None,
            created_at=utc_now(),
        )
        db.add(row)
        db.flush()
        audit(db, tenant_id, user_id, 'schedule.event_rule_created', 'cron_job', str(job.id),
              {'rule_id': str(row.id), 'source_kind': source_kind})
        return serialize_rule(row, secret_once=secret_once)


def list_event_rules(db: Session, principal: Principal, tenant_id: UUID, job_id: str) -> list[dict[str, Any]]:
    from .service import _member, _owned
    with db.begin():
        user_id = _member(db, principal, tenant_id)
        job = _owned(db, user_id, tenant_id, job_id, manager_may_see=True)
        rows = db.scalars(select(AutomationEventRuleRecord).where(
            AutomationEventRuleRecord.job_id == job.id
        ).order_by(AutomationEventRuleRecord.created_at)).all()
        return [serialize_rule(r) for r in rows]


def delete_event_rule(db: Session, principal: Principal, tenant_id: UUID, job_id: str, rule_id: str) -> None:
    from .service import _member, _owned
    try:
        parsed_rule_id = UUID(rule_id)
    except ValueError:
        raise ScheduleError('event_rule_not_found', 'no such event rule') from None
    with db.begin():
        user_id = _member(db, principal, tenant_id)
        job = _owned(db, user_id, tenant_id, job_id)
        row = db.get(AutomationEventRuleRecord, parsed_rule_id)
        if row is None or row.job_id != job.id:
            raise ScheduleError('event_rule_not_found', 'no such event rule')
        db.delete(row)
        audit(db, tenant_id, user_id, 'schedule.event_rule_deleted', 'cron_job', str(job.id), {'rule_id': rule_id})


def ingest_event_for_rule(
    db: Session,
    rule_id: UUID,
    *,
    external_event_id: str,
    payload: dict[str, Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run Stage-1 filter/dedupe/cooldown for one rule and launch a Stage-2 event run if matched."""
    from .service import trigger_event_job
    now = now or utc_now()
    ext_id = str(external_event_id or '').strip()[:160] or str(new_id())
    with db.begin():
        rule = db.get(AutomationEventRuleRecord, rule_id)
        if rule is None or not rule.enabled:
            raise ScheduleError('event_rule_not_found', 'event rule is unavailable')
        job = db.get(CronJobRecord, rule.job_id)
        if job is None or job.state != 'active':
            return {'status': 'dropped_by_rule', 'reason': 'job_not_active', 'job_run_id': None}
        existing = db.scalar(select(AutomationEventInboxRecord.id).where(
            AutomationEventInboxRecord.rule_id == rule.id,
            AutomationEventInboxRecord.external_event_id == ext_id,
        ).limit(1))
        if existing is not None:
            return {'status': 'deduped', 'job_run_id': None}

        if not matches_filter(rule.filter_expr, payload):
            inbox = AutomationEventInboxRecord(
                id=new_id(), rule_id=rule.id, tenant_id=rule.tenant_id, external_event_id=ext_id,
                payload=payload, filter_status='dropped_by_rule', job_run_id=None, received_at=now,
            )
            db.add(inbox)
            return {'status': 'dropped_by_rule', 'job_run_id': None}

        last_trig = rule.last_triggered_at
        if last_trig is not None:
            if last_trig.tzinfo is None:
                last_trig = last_trig.replace(tzinfo=now.tzinfo)
            if rule.cooldown_seconds > 0 and (now - last_trig) < timedelta(seconds=rule.cooldown_seconds):
                inbox = AutomationEventInboxRecord(
                    id=new_id(), rule_id=rule.id, tenant_id=rule.tenant_id, external_event_id=ext_id,
                    payload=payload, filter_status='cooldown', job_run_id=None, received_at=now,
                )
                db.add(inbox)
                return {'status': 'cooldown', 'job_run_id': None}

        inbox = AutomationEventInboxRecord(
            id=new_id(), rule_id=rule.id, tenant_id=rule.tenant_id, external_event_id=ext_id,
            payload=payload, filter_status='passed', job_run_id=None, received_at=now,
        )
        db.add(inbox)
        rule.last_triggered_at = now
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            return {'status': 'deduped', 'job_run_id': None}
        inbox_id = inbox.id
        job_id = job.id
        tenant_id = job.tenant_id

    payload_text = json.dumps(payload, ensure_ascii=False, indent=2)[:MAX_PAYLOAD_CHARS]
    job_run = trigger_event_job(db, tenant_id, job_id, event_payload=payload_text, scheduled_at=now)
    with db.begin():
        inbox_row = db.get(AutomationEventInboxRecord, inbox_id)
        if inbox_row is not None:
            inbox_row.filter_status = 'triggered'
            inbox_row.job_run_id = UUID(job_run['id']) if job_run else None
    return {'status': 'triggered', 'job_run_id': job_run['id'] if job_run else None}


def dispatch_internal_event(
    db: Session,
    tenant_id: UUID,
    *,
    source_kind: str,
    external_event_id: str,
    payload: dict[str, Any],
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Fan out an internal event (e.g. ``kb_sync`` or ``market_alert``) to all matching enabled rules."""
    with db.begin():
        rule_ids = db.scalars(select(AutomationEventRuleRecord.id).where(
            AutomationEventRuleRecord.tenant_id == tenant_id,
            AutomationEventRuleRecord.source_kind == source_kind,
            AutomationEventRuleRecord.enabled.is_(True),
        )).all()
    results = []
    for rid in rule_ids:
        results.append(ingest_event_for_rule(db, rid, external_event_id=external_event_id, payload=payload, now=now))
    return results

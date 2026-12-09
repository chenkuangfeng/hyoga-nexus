"""Proactive delivery ledger for automations (openspec 2026-12-09-automation-platform, phase 2).

Execution outcomes (``cron_job_runs``) and external delivery outcomes (``automation_deliveries``) are strictly
decoupled: delivery retries or failures never flip a succeeded run into a failed run.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from nexus_core.platform import new_id, utc_now
from nexus_platform.persistence.models.schedule import (
    AutomationDeliveryRecord,
    CronJobRecord,
    CronJobRunRecord,
)
from .rules import ScheduleError, is_within_active_hours, next_active_window_start

MAX_TARGETS = 8
MAX_ATTEMPTS = 3
LEASE_SECONDS = 90
RETRY_BACKOFF_SECONDS = (30, 120, 300)
VALID_EVENTS = frozenset({'completed', 'failed', 'paused'})
PROACTIVE_IM_KINDS = frozenset({
    'wecom_app', 'wechat', 'qq', 'feishu', 'lark', 'dingtalk',
    'slack', 'telegram', 'mattermost', 'yunzhijia',
})
ATTACHMENT_IM_KINDS = frozenset({'wecom_app', 'wechat', 'qq', 'feishu', 'lark', 'dingtalk'})


def validate_delivery_config(data: object) -> dict[str, Any]:
    """Validate and normalize ``delivery_config`` JSON. Raises ``ScheduleError`` on invalid shapes."""
    if data is None or data == {}:
        return {}
    if not isinstance(data, dict):
        raise ScheduleError('schedule_delivery_invalid', 'delivery_config must be an object')
    raw_targets = data.get('targets', [])
    if not isinstance(raw_targets, list) or len(raw_targets) > MAX_TARGETS:
        raise ScheduleError('schedule_delivery_invalid', f'at most {MAX_TARGETS} delivery targets allowed')
    targets: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for idx, item in enumerate(raw_targets):
        normalized = _validate_target(item, default_key=f'target-{idx + 1}')
        if normalized['key'] in seen_keys:
            raise ScheduleError('schedule_delivery_invalid', f"duplicate target key: {normalized['key']}")
        seen_keys.add(normalized['key'])
        targets.append(normalized)
    failure_dest = None
    if data.get('failure_destination'):
        failure_dest = _validate_target(data['failure_destination'], default_key='failure-destination', allow_events=False)
    suppress_empty = bool(data.get('suppress_empty', False))
    result: dict[str, Any] = {'targets': targets, 'suppress_empty': suppress_empty}
    if failure_dest is not None:
        result['failure_destination'] = failure_dest
    return result


def _validate_target(item: object, *, default_key: str, allow_events: bool = True) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ScheduleError('schedule_delivery_invalid', 'delivery target must be an object')
    kind = str(item.get('kind') or '').strip()
    if kind not in ('im_channel', 'webhook'):
        raise ScheduleError('schedule_delivery_invalid', 'delivery target kind must be im_channel or webhook')
    key = str(item.get('key') or default_key).strip()[:120]
    if not key:
        raise ScheduleError('schedule_delivery_invalid', 'delivery target key is required')
    out: dict[str, Any] = {'key': key, 'kind': kind}
    if kind == 'im_channel':
        raw_cid = str(item.get('channel_id') or '').strip()
        try:
            UUID(raw_cid)
        except ValueError:
            raise ScheduleError('schedule_delivery_invalid', 'im_channel target requires a valid channel_id') from None
        recipient_mode = str(item.get('recipient_mode') or 'owner').strip()
        if recipient_mode not in ('owner', 'explicit'):
            raise ScheduleError('schedule_delivery_invalid', 'recipient_mode must be owner or explicit')
        out['channel_id'] = raw_cid
        out['recipient_mode'] = recipient_mode
        if item.get('send_attachments'):
            out['send_attachments'] = True
        if recipient_mode == 'explicit':
            recipient = str(item.get('recipient') or '').strip()[:128]
            if not recipient:
                raise ScheduleError('schedule_delivery_invalid', 'explicit recipient_mode requires recipient')
            out['recipient'] = recipient
    else:
        url = str(item.get('url') or '').strip()
        parsed = urlparse(url)
        if parsed.scheme not in ('https', 'http') or not parsed.netloc:
            raise ScheduleError('schedule_delivery_invalid', 'webhook target requires a valid http(s) url')
        out['url'] = url[:1000]
        if item.get('secret_ref'):
            out['secret_ref'] = str(item['secret_ref']).strip()[:120]
    if allow_events:
        raw_events = item.get('on_events')
        if raw_events is None:
            events = ['completed']
        elif isinstance(raw_events, list) and raw_events:
            events = [str(e).strip() for e in raw_events if str(e).strip() in VALID_EVENTS]
            if not events:
                raise ScheduleError('schedule_delivery_invalid', 'on_events must contain completed, failed or paused')
        else:
            raise ScheduleError('schedule_delivery_invalid', 'on_events must be a non-empty list')
        out['on_events'] = sorted(set(events))
    return out


def enqueue_deliveries(
    db: Session,
    job: CronJobRecord,
    job_run: CronJobRunRecord,
    *,
    event_kind: str,
    summary_text: str,
    now: datetime | None = None,
) -> list[AutomationDeliveryRecord]:
    """Queue external deliveries inside the caller's active transaction."""
    now = now or utc_now()
    config = job.delivery_config or {}
    if not config:
        return []
    if event_kind == 'completed' and config.get('suppress_empty') and not summary_text.strip():
        return []
    matched: list[dict[str, Any]] = []
    for target in config.get('targets') or []:
        if event_kind in (target.get('on_events') or ['completed']):
            matched.append(target)
    if event_kind in ('failed', 'paused') and config.get('failure_destination'):
        dest = dict(config['failure_destination'])
        dest['key'] = f"failure:{dest.get('key', 'default')}"
        matched.append(dest)
    if not matched:
        return []

    deliver_at = now
    active_hours = job.active_hours
    if active_hours and active_hours.get('policy', 'defer_notify') == 'defer_notify':
        if not is_within_active_hours(active_hours, now, job.timezone):
            deliver_at = next_active_window_start(active_hours, now, job.timezone)

    artifact_meta: list[dict[str, Any]] = []
    if event_kind == 'completed' and job_run.run_id is not None and any(
        t.get('kind') == 'im_channel' and t.get('send_attachments') for t in matched
    ):
        from nexus_platform.persistence.models import ArtifactRecord
        art_rows = db.scalars(select(ArtifactRecord).where(
            ArtifactRecord.tenant_id == job.tenant_id,
            ArtifactRecord.run_id == job_run.run_id,
            ArtifactRecord.owner_user_id == job.owner_user_id,
            ArtifactRecord.deleted_at.is_(None),
        ).order_by(ArtifactRecord.created_at.asc(), ArtifactRecord.name.asc()).limit(20)).all()
        artifact_meta = [
            {'id': str(a.id), 'name': a.name, 'size': a.size, 'mime': a.mime}
            for a in art_rows
        ]

    payload = {
        'job_id': str(job.id),
        'job_name': job.name,
        'job_run_id': str(job_run.id),
        'run_id': str(job_run.run_id) if job_run.run_id else None,
        'session_id': str(job_run.session_id) if job_run.session_id else None,
        'event_kind': event_kind,
        'status': job_run.status,
        'owner_user_id': str(job.owner_user_id),
        'summary': summary_text[:4000],
        'error_code': job_run.error_code or '',
        'paused_reason': job.paused_reason or '',
        'artifacts': artifact_meta,
        'occurred_at': now.isoformat(),
    }
    created: list[AutomationDeliveryRecord] = []
    for target in matched:
        existing = db.scalar(select(AutomationDeliveryRecord.id).where(
            AutomationDeliveryRecord.job_run_id == job_run.id,
            AutomationDeliveryRecord.event_kind == event_kind,
            AutomationDeliveryRecord.target_key == target['key'],
        ).limit(1))
        if existing is not None:
            continue
        row = AutomationDeliveryRecord(
            id=new_id(),
            job_run_id=job_run.id,
            tenant_id=job.tenant_id,
            event_kind=event_kind,
            target_key=target['key'],
            target_kind=target['kind'],
            target_ref=target,
            payload=payload,
            status='pending',
            attempts=0,
            next_retry_at=deliver_at,
            lease_until=None,
            remote_id=None,
            last_error='',
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        created.append(row)
    return created


def claim_due_deliveries(db: Session, *, limit: int = 20, now: datetime | None = None) -> list[AutomationDeliveryRecord]:
    """Claim due pending deliveries (and reclaim expired sending leases)."""
    now = now or utc_now()
    # Expire stale sending leases into unknown (do not blindly resend after crash mid-request).
    db.execute(update(AutomationDeliveryRecord).where(
        AutomationDeliveryRecord.status == 'sending',
        AutomationDeliveryRecord.lease_until < now,
    ).values(status='unknown', lease_until=None, last_error='delivery_lease_expired', updated_at=now))

    due_ids = db.scalars(select(AutomationDeliveryRecord.id).where(
        AutomationDeliveryRecord.status == 'pending',
        or_(AutomationDeliveryRecord.next_retry_at.is_(None), AutomationDeliveryRecord.next_retry_at <= now),
    ).order_by(AutomationDeliveryRecord.created_at).limit(limit)).all()
    claimed: list[AutomationDeliveryRecord] = []
    lease_until = now + timedelta(seconds=LEASE_SECONDS)
    for delivery_id in due_ids:
        updated = db.execute(update(AutomationDeliveryRecord).where(
            AutomationDeliveryRecord.id == delivery_id,
            AutomationDeliveryRecord.status == 'pending',
        ).values(
            status='sending',
            attempts=AutomationDeliveryRecord.attempts + 1,
            lease_until=lease_until,
            updated_at=now,
        )).rowcount
        if updated == 1:
            row = db.get(AutomationDeliveryRecord, delivery_id)
            if row is not None:
                claimed.append(row)
    return claimed


def finish_delivery(
    db: Session,
    delivery_id: UUID,
    *,
    status: str,
    remote_id: str | None = None,
    error: str = '',
    retryable: bool = False,
    now: datetime | None = None,
) -> None:
    """Record delivery outcome; schedules backoff retry when retryable and attempts remain."""
    now = now or utc_now()
    row = db.get(AutomationDeliveryRecord, delivery_id)
    if row is None:
        return
    if status == 'failed' and retryable and row.attempts < MAX_ATTEMPTS:
        delay = RETRY_BACKOFF_SECONDS[min(row.attempts - 1, len(RETRY_BACKOFF_SECONDS) - 1)]
        row.status = 'pending'
        row.next_retry_at = now + timedelta(seconds=delay)
        row.lease_until = None
        row.last_error = error[:300]
        row.updated_at = now
        return
    row.status = status
    row.lease_until = None
    row.remote_id = remote_id[:255] if remote_id else row.remote_id
    row.last_error = error[:300]
    row.updated_at = now


def serialize_delivery(row: AutomationDeliveryRecord) -> dict[str, Any]:
    return {
        'id': str(row.id),
        'job_run_id': str(row.job_run_id),
        'event_kind': row.event_kind,
        'target_key': row.target_key,
        'target_kind': row.target_kind,
        'status': row.status,
        'attempts': row.attempts,
        'next_retry_at': row.next_retry_at.isoformat() if row.next_retry_at else None,
        'remote_id': row.remote_id,
        'last_error': row.last_error,
        'created_at': row.created_at.isoformat(),
        'updated_at': row.updated_at.isoformat(),
    }

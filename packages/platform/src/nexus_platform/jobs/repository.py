"""Transaction-bound enqueue, lease, completion and cancellation operations."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from nexus_core.platform import new_id, utc_now
from nexus_platform.errors import Conflict, NotFound
from nexus_platform.persistence.models import BackgroundJobRecord

ACTIVE_STATES = ('pending', 'running')
TERMINAL_STATES = ('succeeded', 'failed', 'cancelled')


def _aware(value: datetime) -> datetime:
    """Normalize SQLite's naive UTC values before comparing them with application timestamps."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class JobSpec:
    kind: str
    lane: str
    payload: dict[str, Any]
    run_at: datetime
    tenant_id: UUID | None = None
    priority: int = 100
    dedupe_key: str | None = None
    max_attempts: int = 4
    resource_kind: str | None = None
    resource_id: str | None = None


@dataclass(frozen=True)
class ClaimedJob:
    id: UUID
    kind: str
    lane: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    cancellation_requested_at: datetime | None


def enqueue(db: Session, spec: JobSpec) -> BackgroundJobRecord:
    """Insert or refresh one active job in the caller's transaction.

    The partial unique index is the final concurrency guard. Refreshing a pending job keeps its identity so
    monitoring shows one stable queue item while repeated upload/edit triggers coalesce.
    """
    now = utc_now()
    existing = None
    if spec.dedupe_key:
        existing = db.scalar(select(BackgroundJobRecord).where(
            BackgroundJobRecord.dedupe_key == spec.dedupe_key,
            BackgroundJobRecord.state.in_(ACTIVE_STATES),
        ).with_for_update(skip_locked=True))
    if existing is not None:
        return _refresh(existing, spec, now)
    row = BackgroundJobRecord(
        id=new_id(), tenant_id=spec.tenant_id, kind=spec.kind, lane=spec.lane, priority=spec.priority,
        dedupe_key=spec.dedupe_key, state='pending', payload=dict(spec.payload), run_at=spec.run_at,
        attempts=0, max_attempts=max(1, spec.max_attempts), resource_kind=spec.resource_kind,
        resource_id=spec.resource_id, created_at=now, updated_at=now,
    )
    db.add(row)
    if spec.dedupe_key is None:
        return row
    # The partial unique index is the cross-process guard. Resolve a lost race inside a savepoint so the caller's
    # transaction can continue and the second producer observes the row the winner created.
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        if row in db:
            db.expunge(row)
        existing = db.scalar(select(BackgroundJobRecord).where(
            BackgroundJobRecord.dedupe_key == spec.dedupe_key,
            BackgroundJobRecord.state.in_(ACTIVE_STATES),
        ).with_for_update())
        if existing is None:
            raise
        return _refresh(existing, spec, now)
    return row


def _refresh(existing: BackgroundJobRecord, spec: JobSpec, now: datetime) -> BackgroundJobRecord:
    """Coalesce a repeated trigger without replacing an already-running attempt."""
    if existing.state == 'pending':
        # The latest trigger decides the due time. Repeated uploads move a debounced job later, while an explicit
        # rebuild can pull the same pending job forward without creating a second row.
        existing.run_at = _aware(spec.run_at)
        existing.payload = dict(spec.payload)
        existing.priority = spec.priority
        existing.tenant_id = spec.tenant_id
        existing.resource_kind, existing.resource_id = spec.resource_kind, spec.resource_id
        existing.max_attempts = max(existing.max_attempts, max(1, spec.max_attempts))
        existing.updated_at = now
    return existing


def enqueue_job(factory: sessionmaker[Session], spec: JobSpec) -> UUID:
    """Enqueue in a short transaction; returns the row id (existing or new)."""
    with factory() as db, db.begin():
        return enqueue(db, spec).id


def _claimable(now: datetime):
    return and_(
        BackgroundJobRecord.state.in_(ACTIVE_STATES),
        BackgroundJobRecord.run_at <= now,
        or_(BackgroundJobRecord.state == 'pending', BackgroundJobRecord.lease_until.is_(None),
            BackgroundJobRecord.lease_until <= now),
    )


def claim_next(factory: sessionmaker[Session], *, worker_id: str, lane: str, lease_seconds: int,
               now: datetime | None = None) -> ClaimedJob | None:
    """Atomically lease the next due job in one lane, reclaiming expired running rows."""
    now = now or utc_now()
    while True:
        with factory() as db, db.begin():
            row = db.scalar(select(BackgroundJobRecord).where(
                BackgroundJobRecord.lane == lane, _claimable(now),
            ).order_by(BackgroundJobRecord.priority, BackgroundJobRecord.run_at,
                       BackgroundJobRecord.created_at).limit(1).with_for_update(skip_locked=True))
            if row is None:
                return None
            if row.cancellation_requested_at is not None:
                row.state, row.finished_at, row.updated_at = 'cancelled', now, now
                row.lease_owner, row.lease_until = None, None
                continue
            if row.attempts >= row.max_attempts:
                row.state, row.finished_at, row.updated_at = 'failed', now, now
                row.last_error = row.last_error or 'attempt_limit_reached'
                row.lease_owner, row.lease_until = None, None
                continue
            row.state, row.lease_owner = 'running', worker_id
            row.lease_until, row.heartbeat_at = now + timedelta(seconds=lease_seconds), now
            row.started_at = row.started_at or now
            row.attempts += 1
            row.updated_at = now
            return ClaimedJob(row.id, row.kind, row.lane, dict(row.payload or {}), row.attempts,
                              row.max_attempts, row.cancellation_requested_at)


def heartbeat(factory: sessionmaker[Session], job_id: UUID, worker_id: str, lease_seconds: int,
              now: datetime | None = None) -> bool:
    """Renew a lease only while this worker still owns the running job."""
    now = now or utc_now()
    with factory() as db, db.begin():
        updated = db.execute(update(BackgroundJobRecord).where(
            BackgroundJobRecord.id == job_id, BackgroundJobRecord.state == 'running',
            BackgroundJobRecord.lease_owner == worker_id,
        ).values(heartbeat_at=now, lease_until=now + timedelta(seconds=lease_seconds), updated_at=now)).rowcount
        return updated == 1


def is_cancelled(factory: sessionmaker[Session], job_id: UUID) -> bool:
    with factory() as db:
        row = db.get(BackgroundJobRecord, job_id)
        return row is not None and (row.cancellation_requested_at is not None or row.state == 'cancelled')


def finish(factory: sessionmaker[Session], job_id: UUID, worker_id: str, state: str, *,
           error: str | None = None, now: datetime | None = None) -> bool:
    """Move a running job to a terminal state; stale owners cannot finish a reclaimed job."""
    if state not in TERMINAL_STATES:
        raise ValueError('finish state must be succeeded, failed or cancelled')
    now = now or utc_now()
    with factory() as db, db.begin():
        row = db.get(BackgroundJobRecord, job_id, with_for_update=True)
        if row is None or row.state != 'running' or row.lease_owner != worker_id:
            return False
        row.state, row.last_error, row.finished_at, row.updated_at = state, error[:2000] if error else None, now, now
        row.lease_owner, row.lease_until = None, None
        return True


def retry(factory: sessionmaker[Session], job_id: UUID, worker_id: str, *, error: str,
          delay_seconds: float, now: datetime | None = None) -> bool:
    """Release a lease back to pending with backoff, unless this worker lost ownership."""
    now = now or utc_now()
    with factory() as db, db.begin():
        row = db.get(BackgroundJobRecord, job_id, with_for_update=True)
        if row is None or row.state != 'running' or row.lease_owner != worker_id:
            return False
        row.last_error = error[:2000]
        row.state = 'pending'
        row.run_at = now + timedelta(seconds=max(0.0, delay_seconds))
        row.lease_owner, row.lease_until, row.heartbeat_at = None, None, None
        row.updated_at = now
        return True


def cancel_row(row: BackgroundJobRecord, *, now: datetime | None = None) -> BackgroundJobRecord:
    """Apply cancellation state to one locked row."""
    now = now or utc_now()
    if row.state == 'pending':
        row.state, row.cancellation_requested_at = 'cancelled', now
        row.finished_at, row.lease_owner, row.lease_until, row.updated_at = now, None, None, now
    elif row.state == 'running':
        row.cancellation_requested_at = row.cancellation_requested_at or now
        row.updated_at = now
    elif row.state == 'cancelled':
        return row
    else:
        raise Conflict('Only pending or running jobs can be cancelled')
    return row


def request_cancel(db: Session, tenant_id: UUID, job_id: UUID, *, now: datetime | None = None) -> BackgroundJobRecord:
    """Cancel a queued job or mark a running job for cooperative cancellation."""
    row = db.scalar(select(BackgroundJobRecord).where(
        BackgroundJobRecord.id == job_id, BackgroundJobRecord.tenant_id == tenant_id,
    ).with_for_update())
    if row is None:
        raise NotFound('Background job not found')
    return cancel_row(row, now=now)


def cancel_job(factory: sessionmaker[Session], tenant_id: UUID, job_id: UUID) -> BackgroundJobRecord:
    with factory() as db, db.begin():
        return request_cancel(db, tenant_id, job_id)


def get_job(factory: sessionmaker[Session], tenant_id: UUID, job_id: UUID) -> BackgroundJobRecord | None:
    with factory() as db:
        return db.scalar(select(BackgroundJobRecord).where(
            BackgroundJobRecord.id == job_id, BackgroundJobRecord.tenant_id == tenant_id))

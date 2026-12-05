"""Transactional compaction recovery; generation occurs outside these short database transactions."""
from __future__ import annotations

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from nexus_core.platform import new_id, utc_now
from nexus_platform.persistence.models import ContextCompactionStateRecord, SessionRecord
from .summaries import effective_handoff


def claim(db, run, scope_key: str, timeout: int) -> dict:
    """CAS-claim one probe/request lease; a loser must not issue a paid summary request."""
    key = (run.session_id, scope_key)
    row = db.get(ContextCompactionStateRecord, key)
    if row is None:
        try:
            with db.begin_nested():
                db.add(ContextCompactionStateRecord(session_id=run.session_id, scope_key=scope_key,
                    tenant_id=run.tenant_id, version=0, state={}, updated_at=utc_now()))
                db.flush()
        except IntegrityError:
            pass
        row = db.get(ContextCompactionStateRecord, key)
    state = dict(row.state)
    now = utc_now().timestamp()
    if state.get('cooldown_until', 0) > now:
        return {'allowed': False, 'reason': 'summary_cooldown', 'retry_at': state['cooldown_until']}
    if state.get('lease_until', 0) > now:
        return {'allowed': False, 'reason': 'summary_probe_in_progress'}
    lease = str(new_id())
    state.update(lease=lease, lease_until=now + timeout + 10, source_run_id=str(run.id))
    count = db.execute(update(ContextCompactionStateRecord).where(
        ContextCompactionStateRecord.session_id == run.session_id,
        ContextCompactionStateRecord.scope_key == scope_key,
        ContextCompactionStateRecord.version == row.version).values(
            state=state, version=row.version + 1, updated_at=utc_now())).rowcount
    if count != 1:
        return {'allowed': False, 'reason': 'summary_probe_in_progress'}
    session = db.get(SessionRecord, run.session_id)
    base = effective_handoff(db, run.session_id)
    return {'allowed': True, 'lease': lease, 'scope_key': scope_key,
            'watermark': session.watermark, 'base_id': str(base.id) if base else None}


def settle(db, run, ticket: dict, error: str | None) -> None:
    """Only the current lease owner can update streak/cooldown; stale workers have no effect."""
    row = db.get(ContextCompactionStateRecord, (run.session_id, ticket['scope_key']))
    if row is None or row.state.get('lease') != ticket.get('lease'):
        return
    state = dict(row.state)
    neutral = error in ('cancelled', 'interrupted', 'run_authorization_denied', 'summary_snapshot_stale')
    failures = state.get('failures', 0) if neutral else state.get('failures', 0) + 1 if error else 0
    # Structural rejection and actual generation failure are recorded separately.
    structural = error in ('summary_not_smaller', 'summary_above_budget', 'protected_context_above_budget')
    state.update(failures=failures, last_error=error, lease_until=0, lease=None)
    delay = min(900, 30 * 2 ** min(failures - 1, 5)) if failures else 0
    if structural:
        state['ineffective'] = state.get('ineffective', 0) + 1
        delay = 60
    state['cooldown_until'] = state.get('cooldown_until', 0) if neutral else utc_now().timestamp() + delay if delay else 0
    db.execute(update(ContextCompactionStateRecord).where(
        ContextCompactionStateRecord.session_id == run.session_id,
        ContextCompactionStateRecord.scope_key == ticket['scope_key'],
        ContextCompactionStateRecord.version == row.version).values(
            version=row.version + 1, state=state, updated_at=utc_now()))


def feedback(db, run, scope_key: str, effective: bool) -> None:
    """Record one same-basis provider-usage verdict; absence of usage is not a verdict."""
    row = db.get(ContextCompactionStateRecord, (run.session_id, scope_key))
    if row is None:
        return
    state = dict(row.state)
    state['ineffective'] = 0 if effective else state.get('ineffective', 0) + 1
    if state['ineffective'] >= 2:
        state['cooldown_until'] = max(state.get('cooldown_until', 0), utc_now().timestamp() + 60)
    db.execute(update(ContextCompactionStateRecord).where(
        ContextCompactionStateRecord.session_id == run.session_id,
        ContextCompactionStateRecord.scope_key == scope_key,
        ContextCompactionStateRecord.version == row.version).values(
            version=row.version + 1, state=state, updated_at=utc_now()))

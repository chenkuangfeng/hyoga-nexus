"""Durable GA intervene/keyinfo translated from WeKnora steer's persist-before-consume flow."""
from uuid import UUID
from sqlalchemy import select, update
from nexus_core.platform import new_id, utc_now
from nexus_core.runtime import ModelMessage
from nexus_platform.models.provider_settings import context
from nexus_platform.persistence.models import RunRecord, RunDirectiveRecord
from nexus_platform.persistence.models.event import RunEventRecord
from nexus_platform.errors import NotFound, Conflict
from nexus_platform.authz.audit import audit
from nexus_platform.runs.service import append_event


def submit(db, principal, tenant_id, run_id, content: str, key: str):
    """Append a correction to the owner's active Run; duplicate keys cannot change content."""
    if not content.strip() or len(content) > 8000 or not key.strip() or len(key) > 255:
        raise ValueError('Correction and idempotency key are required within size limits')
    with db.begin():
        # SQLite 忽略 FOR UPDATE，先预占写锁，避免终态或相同幂等键并发插入。
        if db.get_bind().dialect.name == 'sqlite':
            db.execute(update(RunRecord).where(RunRecord.id == run_id, RunRecord.tenant_id == tenant_id)
                       .values(id=RunRecord.id).execution_options(synchronize_session=False))
        user, _ = context(db, principal, tenant_id)
        run = db.scalar(select(RunRecord).where(RunRecord.id == run_id,
            RunRecord.tenant_id == tenant_id, RunRecord.principal_id == user.id).with_for_update())
        if not run:
            raise NotFound('Run not found')
        previous = db.scalar(select(RunDirectiveRecord).where(RunDirectiveRecord.run_id == run_id, RunDirectiveRecord.idempotency_key == key))
        if previous:
            if previous.content != content:
                raise Conflict('Idempotency key already has another correction')
            return previous
        # Confirmed busy-queue rule: a queued Run may only be cancelled, so corrections are accepted only while running.
        if run.status != 'running' or run.cancel_requested_at:
            raise Conflict('Run is not accepting corrections')
        if run.config_snapshot.get('runtime_type') == 'codex' and not db.scalar(
            select(RunEventRecord.id).where(RunEventRecord.run_id == run.id,
                RunEventRecord.event_type == 'runtime.steer_ready').limit(1)
        ):
            raise Conflict('Codex turn is not accepting corrections')
        row = RunDirectiveRecord(id=new_id(), run_id=run_id, principal_id=user.id, content=content,
                                 idempotency_key=key, created_at=utc_now())
        db.add(row)
        append_event(db, run_id, 'input.queued', {'directive_id': str(row.id)})
        audit(db, tenant_id, user.id, 'run.steered', 'run', str(run_id))
        return row


def consume(db, run, add_message):
    """Called inside the leased Run transaction; append and consume atomically in source order."""
    rows = db.scalars(select(RunDirectiveRecord).where(RunDirectiveRecord.run_id == run.id,
        RunDirectiveRecord.consumed_at.is_(None)).order_by(RunDirectiveRecord.created_at, RunDirectiveRecord.id).with_for_update())
    messages = []
    for row in rows:
        if row.principal_id != run.principal_id:
            raise Conflict('Correction principal mismatch')
        message = ModelMessage('user', row.content, source_id=str(row.id))
        # The submission receipt and durable bubble share an ID across refresh and replay.
        add_message(db, run, message, origin='user_steer', message_id=row.id)
        row.consumed_at = utc_now()
        append_event(db, run.id, 'input.injected', {'directive_id': str(row.id)})
        messages.append(message)
    return messages


def _pending_codex(db, run):
    """调用方已锁定 Run。以同事务写入的事件区分待投递、已尝试与失败。"""
    rows = db.scalars(select(RunDirectiveRecord).where(
        RunDirectiveRecord.run_id == run.id, RunDirectiveRecord.consumed_at.is_(None)
    ).order_by(RunDirectiveRecord.created_at, RunDirectiveRecord.id)).all()
    if not rows:
        return
    states = {payload['directive_id']: kind for kind, payload in db.execute(
        select(RunEventRecord.event_type, RunEventRecord.payload).where(
            RunEventRecord.run_id == run.id,
            RunEventRecord.event_type.in_(('input.dispatching', 'input.failed'))
        ).order_by(RunEventRecord.sequence)
    )}
    for row in rows:
        state = states.get(str(row.id))
        if state != 'input.failed':
            yield row, state


def claim_codex(db, run):
    """先记录投递尝试，进程退出或回执超时后禁止再次投递。"""
    if run.cancel_requested_at:
        return None
    for row, state in _pending_codex(db, run):
        if state is None:
            if row.principal_id != run.principal_id:
                raise Conflict('Correction principal mismatch')
            append_event(db, run.id, 'input.dispatching', {'directive_id': str(row.id)})
            return str(row.id), row.content
    return None


def resolve_codex(db, run, directive_id, accepted, add_message):
    """只确认本次 Run 中已领取的指令，重复或迟到的回执不会追加消息。"""
    for row, state in _pending_codex(db, run):
        if str(row.id) != directive_id or state != 'input.dispatching':
            continue
        if not accepted:
            append_event(db, run.id, 'input.failed', {'directive_id': directive_id, 'reason': 'unconfirmed'})
            return
        message = ModelMessage('user', row.content, source_id=directive_id)
        add_message(db, run, message, origin='user_steer', message_id=row.id)
        row.consumed_at = utc_now()
        append_event(db, run.id, 'input.injected', {'directive_id': directive_id})
        return


def close_codex(db, run):
    """在终态事件之前关闭所有未完成的回执，区分未发送和结果未知。"""
    for row, state in _pending_codex(db, run):
        append_event(db, run.id, 'input.failed', {
            'directive_id': str(row.id), 'reason': 'unconfirmed' if state else 'turn_ended',
        })

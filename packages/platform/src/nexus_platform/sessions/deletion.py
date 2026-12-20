"""Recoverable owner-scoped conversation deletion, including all stored artifact versions.

A ``deleting`` Session is the durable work item. Files are removed before the final
transaction deletes their records, so an OS failure leaves enough information to retry.
No function here executes or replays a model/tool operation.
"""
from __future__ import annotations

import logging
import shutil
from datetime import timezone
from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from nexus_core.platform import Principal, RunStatus, utc_now
from nexus_core.runtime import RuntimeOutcome
from nexus_platform.authz.audit import audit
from nexus_platform.errors import Conflict, NotFound
from nexus_platform.identity.service import require_membership, require_tenant, resolve_user
from nexus_platform.persistence.models import (
    Base, ActionApprovalRecord, AgentRecord, ArtifactRecord, ContextSummaryRecord,
    MemoryDraftRecord, MemoryVersionRecord, OutboxRecord, RunDirectiveRecord, RunRecord,
    SessionAdmissionRecord, SessionRecord, TenantRecord, UserRecord,
)
from nexus_platform.persistence.models.channel import ChannelDeliveryRecord
from nexus_platform.runs.completion import _finish
from nexus_platform.runs.events import append_event

log = logging.getLogger(__name__)
ACTIVE = ('queued', 'running', 'waiting_input', 'waiting_approval')


class SessionUnavailable(NotFound):
    """Owner-scoped absence after membership validation, distinct from revoked access."""
    code = 'session_unavailable'


def request_deletion(db: Session, principal: Principal, tenant_id: UUID,
                     session_id: UUID, *, force: bool = False) -> bool:
    """Request deletion; return True only when data and local files have been removed.

    Raises NotFound outside the owner's tenant/session and Conflict for a non-force
    request with unfinished work. A False result is HTTP 202 and is safe to retry.
    """
    with db.begin():
        user = resolve_user(db, principal)
        require_tenant(db, tenant_id)
        require_membership(db, tenant_id, user.id)
        source = db.scalar(select(SessionRecord).where(
            SessionRecord.id == session_id, SessionRecord.tenant_id == tenant_id,
            SessionRecord.owner_user_id == user.id).with_for_update().execution_options(populate_existing=True))
        if source is None:
            raise SessionUnavailable('Session unavailable')
        runs = list(db.scalars(select(RunRecord).where(
            RunRecord.session_id == session_id).with_for_update().execution_options(populate_existing=True)))
        if source.status != 'deleting':
            if not force:
                if any(run.status in ACTIVE for run in runs):
                    raise Conflict('Finish or cancel the active Run before deleting this conversation')
                if db.scalar(select(SessionAdmissionRecord.seq).where(
                        SessionAdmissionRecord.session_id == session_id,
                        SessionAdmissionRecord.status.in_(('queued', 'started', 'unknown'))).limit(1)):
                    raise Conflict('Resolve the pending Run admission before deleting this conversation')
            source.status = 'deleting'
            audit(db, tenant_id, user.id, 'session.delete_requested', 'session', str(session_id), {'force': force})
        # Retire queued channel replies before cancellation can make them deliverable.
        db.execute(delete(ChannelDeliveryRecord).where(
            ChannelDeliveryRecord.run_id.in_([run.id for run in runs]),
            ChannelDeliveryRecord.status == 'pending'))
        for run in runs:
            if not RunStatus(run.status).terminal:
                first_cancel = run.cancel_requested_at is None
                run.cancel_requested_at = run.cancel_requested_at or utc_now()
                # Running executions own tool shutdown and artifact collection. Their
                # heartbeat sees this flag; waiting and queued Runs have nothing executing.
                if run.status != 'running':
                    _finish(db, run, RuntimeOutcome('cancelled', 'session_deleted'))
                if first_cancel:
                    append_event(db, run.id, 'run.cancel_requested', {'status': run.status})
    completed = complete_deletion(db, session_id)
    if not completed:
        from nexus_platform.jobs import JobSpec, enqueue
        with db.begin():
            enqueue(db, JobSpec(
                kind='session.deletion', lane='maintenance', tenant_id=tenant_id,
                payload={'session_id': str(session_id)}, run_at=utc_now(),
                dedupe_key=f'session-deletion:{session_id}', max_attempts=4,
                resource_kind='session', resource_id=str(session_id),
            ))
    return completed


def _valid_dir_segment(value: str) -> bool:
    return (
        isinstance(value, str) and bool(value) and len(value) <= 120
        and value not in ('.', '..') and not value.startswith('.')
        and not any(ch in value for ch in ('/', '\\', '\x00'))
    )


def _remove_files(session_dirs: tuple[str, str, str, str] | None, storage_keys: list[str]) -> None:
    """Remove registered copies and session-local workspaces, never shared user data.

    Invalid or symlinked parent paths fail closed and leave the durable work item pending.
    Missing files count as already removed, including retries after a rolled-back DB write.
    """
    from nexus_platform.artifacts.service import artifacts_root
    from nexus_sandbox.settings import load_config

    root = artifacts_root().resolve()
    for storage_key in storage_keys:
        path = root / storage_key
        # Unlink a final symlink itself; never traverse a symlinked parent.
        parent = path.parent.resolve()
        if parent != root and root not in parent.parents:
            raise OSError('Artifact storage path escapes its root')
        path.unlink(missing_ok=True)
    if session_dirs is None:
        return
    tenant_dir, agent_dir, user_dir, session_dir = session_dirs
    if not all(_valid_dir_segment(part) for part in session_dirs):
        raise OSError('Session workspace path escapes its root')
    workspace_root = Path(load_config().workspace_root).resolve()
    cursor = workspace_root / 'tenants'
    for segment in (tenant_dir, 'agents', agent_dir, 'users', user_dir, 'sessions'):
        if cursor.is_symlink():
            raise OSError('Session workspace path escapes its root')
        cursor = cursor / segment
    if cursor.is_symlink():
        raise OSError('Session workspace path escapes its root')
    directory = cursor / session_dir
    resolved_parent = directory.parent.resolve()
    if resolved_parent != cursor.resolve() or (resolved_parent != workspace_root and workspace_root not in resolved_parent.parents):
        raise OSError('Session workspace path escapes its root')
    if directory.is_symlink():
        directory.unlink()
    elif directory.exists():
        shutil.rmtree(directory)
    try:
        if cursor.is_dir() and not cursor.is_symlink():
            cursor.rmdir()
    except OSError:
        pass


def complete_deletion(db: Session, session_id: UUID) -> bool:
    """Acquire the same file-publication lock before DB locks to avoid copy/delete deadlocks."""
    from nexus_sandbox import leases
    from nexus_sandbox.settings import load_config
    with db.begin():
        source = db.get(SessionRecord, session_id)
        if source is None:
            return True
        tenant_id = source.tenant_id
    try:
        lock = leases.try_reap(Path(load_config().workspace_root).resolve(),
                              leases.session_name(str(tenant_id), str(session_id)), 0)
        if lock is None:
            return False
        with lock:
            return _complete_deletion_locked(db, session_id)
    except OSError:
        log.warning('Session cleanup lock unavailable', extra={'session_id': str(session_id)}, exc_info=True)
        return False


def _complete_deletion_locked(db: Session, session_id: UUID) -> bool:
    """Advance a durable deletion; wait for live leases, retry OS failures on the next pass.

    The caller must have authorized and persisted ``deleting`` first. Worker callers may
    only process such rows. An expired execution is fenced and interrupted, never replayed.
    """
    try:
        with db.begin():
            source = db.scalar(select(SessionRecord).where(
                SessionRecord.id == session_id).with_for_update().execution_options(populate_existing=True))
            if source is None:
                return True
            if source.status != 'deleting':
                return False
            now = utc_now()
            runs = list(db.scalars(select(RunRecord).where(
                RunRecord.session_id == session_id).with_for_update().execution_options(populate_existing=True)))
            # A valid delivery may still be assembling context or closing background jobs.
            for run in runs:
                if run.status in ('running', 'waiting_approval'):
                    leases = [run.lease_until, *db.scalars(select(OutboxRecord.lease_until).where(
                        OutboxRecord.run_id == run.id, OutboxRecord.completed_at.is_(None),
                        OutboxRecord.message_type == 'run.execute'))]
                    # SQLite returns naive UTC; preserve offsets on aware DB timestamps.
                    if any(value and value.replace(tzinfo=value.tzinfo or timezone.utc) > now for value in leases):
                        return False
            for run in runs:
                if not RunStatus(run.status).terminal:
                    _finish(db, run, RuntimeOutcome('interrupted', 'session_deleted'))
            db.flush()
            # Aggregate usage before removing the source events/Run, even when deletion
            # wins the race with the worker's normal after-run accounting hook.
            from nexus_platform.usage.service import record_run_usage
            for run in runs:
                record_run_usage(db, run.id)
            tenant = db.get(TenantRecord, source.tenant_id)
            agent = db.get(AgentRecord, source.agent_id)
            owner = db.get(UserRecord, source.owner_user_id)
            session_dirs = (
                (tenant.workspace_dir_name, agent.workspace_dir_name, owner.workspace_dir_name, source.workspace_dir_name)
                if (tenant and agent and owner and tenant.workspace_dir_name and agent.workspace_dir_name
                    and owner.workspace_dir_name and source.workspace_dir_name)
                else None
            )
            storage_keys = list(db.scalars(select(ArtifactRecord.storage_key).where(
                ArtifactRecord.session_id == session_id)))
            from nexus_platform.persistence.models import RuntimeSessionBindingRecord
            codex_owner_id = source.owner_user_id
            codex_thread_ids = tuple(
                thread for thread in db.scalars(select(RuntimeSessionBindingRecord.external_session_id).where(
                    RuntimeSessionBindingRecord.session_id == session_id,
                    RuntimeSessionBindingRecord.runtime_type == 'codex'))
                if thread
            )
        # Do not hold database locks during filesystem I/O. The durable deleting state
        # blocks submissions, and our publication lock excludes new artifact copies.
        _remove_files(session_dirs, storage_keys)
        from .codex_bindings import remove_legacy_session_codex_home, remove_session_codex_rollouts
        from nexus_sandbox.settings import load_config as _load_sandbox_cfg
        codex_root = Path(_load_sandbox_cfg().workspace_root).resolve()
        remove_session_codex_rollouts(codex_root, source.tenant_id, codex_owner_id, codex_thread_ids)
        remove_legacy_session_codex_home(codex_root, source.tenant_id, session_id)
        with db.begin():
            source = db.scalar(select(SessionRecord).where(
                SessionRecord.id == session_id).with_for_update().execution_options(populate_existing=True))
            if source is None:
                return True
            if source.status != 'deleting':
                return False
            ids = list(db.scalars(select(RunRecord.id).where(RunRecord.session_id == session_id)))
            # Published memory is independent content. Keep its draft provenance while
            # detaching Run references; unpublished drafts remain Run-scoped and cascade.
            published_drafts = select(MemoryVersionRecord.source_draft_id)
            db.execute(update(MemoryDraftRecord).where(
                MemoryDraftRecord.source_run_id.in_(ids), MemoryDraftRecord.id.in_(published_drafts))
                .values(source_run_id=None))
            db.execute(update(MemoryVersionRecord).where(MemoryVersionRecord.source_run_id.in_(ids))
                       .values(source_run_id=None))
            db.execute(delete(ContextSummaryRecord).where(
                (ContextSummaryRecord.session_id == session_id) | ContextSummaryRecord.source_run_id.in_(ids)))
            db.execute(delete(ActionApprovalRecord).where(ActionApprovalRecord.run_id.in_(ids)))
            db.execute(delete(RunDirectiveRecord).where(RunDirectiveRecord.run_id.in_(ids)))
            audit(db, source.tenant_id, source.owner_user_id, 'session.deleted', 'session', str(session_id),
                  {'runs': len(ids), 'artifacts_deleted': True})
            # Mirror declared cascades explicitly, including legacy SQLite connections
            # that were opened without PRAGMA foreign_keys=ON. Reverse FK order removes
            # tool outputs before invocations and draft dependents before Runs.
            for table in reversed(Base.metadata.sorted_tables):
                conditions = []
                for fk in table.foreign_keys:
                    if fk.ondelete == 'CASCADE' and fk.column.name == 'id':
                        if fk.column.table.name == 'sessions':
                            conditions.append(fk.parent == session_id)
                        elif fk.column.table.name == 'runs':
                            conditions.append(fk.parent.in_(ids))
                if conditions:
                    db.execute(delete(table).where(or_(*conditions)))
            db.delete(source)
        return True
    except OSError:
        log.warning('Session file cleanup pending; will retry', extra={'session_id': str(session_id)}, exc_info=True)
        return False


def deletion_tick(factory: sessionmaker[Session], *, limit: int = 10) -> bool:
    """Retry pending deletions after worker restart and independently of browser polling."""
    with factory() as db:
        ids = list(db.scalars(select(SessionRecord.id).where(SessionRecord.status == 'deleting')
                              .order_by(SessionRecord.updated_at).limit(limit)))
    completed = False
    for session_id in ids:
        try:
            with factory() as db:
                # Rotate attempted rows so one locked file or long-running cancellation
                # cannot monopolize the bounded queue and starve later deletions.
                with db.begin():
                    db.execute(update(SessionRecord).where(
                        SessionRecord.id == session_id, SessionRecord.status == 'deleting')
                        .values(updated_at=utc_now()))
                completed = complete_deletion(db, session_id) or completed
        except Exception:
            log.exception('Session deletion pending', extra={'session_id': str(session_id)})
    return completed

"""Session-to-Codex thread mapping (``runtime_session_bindings``) and isolated ``CODEX_HOME`` management."""
from __future__ import annotations

import shutil
from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from nexus_core.platform import new_id, utc_now
from nexus_platform.persistence.models import RuntimeSessionBindingRecord, SessionRecord

CODEX_RUNTIME_TYPE = "codex"
CODEX_BINDING_SCOPE = "app_server"
CODEX_HOMES_DIRNAME = ".codex_homes"


def session_codex_home(workspace_root: Path, tenant_id: UUID, session_id: UUID) -> Path:
    """Return the controlled per-session ``CODEX_HOME`` directory outside the writable workspace tree.

    Placed under ``<workspace_root>/.codex_homes/<tenant_id>/<session_id>`` rather than inside the
    session's ``cwd`` so Codex's ``workspace-write`` shell commands cannot read or tamper with
    ``config.toml``, authentication state or raw thread rollout files.
    """
    root = Path(workspace_root).resolve()
    target = (root / CODEX_HOMES_DIRNAME / str(tenant_id) / str(session_id)).resolve()
    if root not in target.parents:
        raise ValueError("Resolved CODEX_HOME escapes workspace root")
    return target


def remove_session_codex_home(workspace_root: Path, tenant_id: UUID, session_id: UUID) -> None:
    """Delete a session's isolated ``CODEX_HOME`` if it exists."""
    target = session_codex_home(workspace_root, tenant_id, session_id)
    if target.is_symlink():
        target.unlink()
    elif target.exists():
        shutil.rmtree(target)
    tenant_dir = target.parent
    try:
        if tenant_dir.is_dir() and not tenant_dir.is_symlink():
            tenant_dir.rmdir()
    except OSError:
        pass


def copy_session_codex_home(
    workspace_root: Path,
    *,
    tenant_id: UUID,
    source_session_id: UUID,
    target_session_id: UUID,
) -> None:
    """Copy ``sessions/`` rollout files from ``source_session_id`` so ``thread/fork`` can locate the parent thread."""
    source_home = session_codex_home(workspace_root, tenant_id, source_session_id)
    if not source_home.is_dir() or source_home.is_symlink():
        return
    target_home = session_codex_home(workspace_root, tenant_id, target_session_id)
    target_home.mkdir(parents=True, exist_ok=True)
    for subdir_name in ("sessions", "archived_sessions"):
        src_sub = source_home / subdir_name
        if src_sub.is_dir() and not src_sub.is_symlink():
            dst_sub = target_home / subdir_name
            shutil.copytree(src_sub, dst_sub, symlinks=False, dirs_exist_ok=True)


def get_codex_binding(db: Session, session_id: UUID) -> RuntimeSessionBindingRecord | None:
    return db.scalar(
        select(RuntimeSessionBindingRecord).where(
            RuntimeSessionBindingRecord.session_id == session_id,
            RuntimeSessionBindingRecord.runtime_type == CODEX_RUNTIME_TYPE,
            RuntimeSessionBindingRecord.runtime_scope == CODEX_BINDING_SCOPE,
        )
    )


def upsert_codex_binding(
    db: Session,
    session_id: UUID,
    thread_id: str,
    *,
    forked_from: str | None = None,
) -> RuntimeSessionBindingRecord:
    """Persist the active Codex ``thread_id`` for ``session_id`` and clear any pending fork marker."""
    now = utc_now()
    row = get_codex_binding(db, session_id)
    caps: dict[str, object] = {"conversation_resume": True, "thread_fork": True}
    if forked_from:
        caps["forked_from_thread_id"] = forked_from
    if row is None:
        row = RuntimeSessionBindingRecord(
            id=new_id(),
            session_id=session_id,
            runtime_type=CODEX_RUNTIME_TYPE,
            runtime_scope=CODEX_BINDING_SCOPE,
            external_session_id=thread_id,
            recovery_capabilities=caps,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
    else:
        row.external_session_id = thread_id
        row.recovery_capabilities = caps
        row.updated_at = now
    return row


def clear_codex_binding(db: Session, session_id: UUID) -> None:
    """Drop stored Codex thread bindings (for example after transcript rewind or failed resume)."""
    db.execute(
        delete(RuntimeSessionBindingRecord).where(
            RuntimeSessionBindingRecord.session_id == session_id,
            RuntimeSessionBindingRecord.runtime_type == CODEX_RUNTIME_TYPE,
        )
    )


def prepare_codex_fork_binding(
    db: Session,
    *,
    source: SessionRecord,
    branch: SessionRecord,
    is_full_tail_fork: bool,
) -> None:
    """Stage ``pending_fork_from_thread_id`` on a branched Codex session when branching from the latest turn.

    Mid-conversation truncated branches intentionally start a fresh Codex thread from the truncated
    authorized platform transcript so discarded later turns do not remain inside Codex's rollout.
    """
    if not is_full_tail_fork:
        return
    if source.runtime_type != CODEX_RUNTIME_TYPE or branch.runtime_type != CODEX_RUNTIME_TYPE:
        return
    source_binding = get_codex_binding(db, source.id)
    if source_binding is None:
        return
    parent_tid = source_binding.external_session_id or str(
        (source_binding.recovery_capabilities or {}).get("pending_fork_from_thread_id") or ""
    )
    origin_sid = (
        str(source.id)
        if source_binding.external_session_id
        else str((source_binding.recovery_capabilities or {}).get("source_session_id") or source.id)
    )
    if not parent_tid:
        return
    now = utc_now()
    db.add(
        RuntimeSessionBindingRecord(
            id=new_id(),
            session_id=branch.id,
            runtime_type=CODEX_RUNTIME_TYPE,
            runtime_scope=CODEX_BINDING_SCOPE,
            external_session_id="",
            recovery_capabilities={
                "pending_fork_from_thread_id": parent_tid,
                "source_session_id": origin_sid,
            },
            created_at=now,
            updated_at=now,
        )
    )

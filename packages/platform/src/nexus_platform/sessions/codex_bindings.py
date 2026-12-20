"""Session-to-Codex thread mapping (``runtime_session_bindings``) and user-level ``CODEX_HOME`` management."""
from __future__ import annotations

import shutil
from contextlib import suppress
from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from nexus_core.platform import new_id, utc_now
from nexus_platform.persistence.models import RuntimeSessionBindingRecord, SessionRecord

CODEX_RUNTIME_TYPE = "codex"
CODEX_BINDING_SCOPE = "app_server"


def user_codex_home(workspace_root: Path, tenant_dir: str, user_dir: str) -> Path:
    """完整保留用户级 CLI 状态，拒绝通过链接重定向。"""
    from nexus_core.workspace import WorkspaceLayout
    target = WorkspaceLayout(workspace_root.resolve(), str(tenant_dir), str(user_dir)).codex_home
    if target.resolve() != target:
        raise ValueError("Resolved CODEX_HOME escapes workspace root")
    return target


def remove_user_codex_home(workspace_root: Path, tenant_dir: str, user_dir: str) -> None:
    """Delete one user's ``CODEX_HOME`` after the member leaves the space."""
    target = user_codex_home(workspace_root, tenant_dir, user_dir)
    if target.is_symlink():
        target.unlink()
    elif target.exists():
        shutil.rmtree(target)
    with suppress(OSError):
        target.parent.rmdir()


def remove_session_codex_rollouts(
    workspace_root: Path, tenant_dir: str, user_dir: str, thread_ids: tuple[str, ...]
) -> None:
    """Delete only the rollout files bound to one deleted session.

    Other sessions of the same user keep their threads; a missing file is not an error.
    """
    if not thread_ids:
        return
    home = user_codex_home(workspace_root, tenant_dir, user_dir)
    if not home.is_dir() or home.is_symlink():
        return
    wanted = set(thread_ids)
    for subdir_name in ("sessions", "archived_sessions"):
        folder = home / subdir_name
        if not folder.is_dir() or folder.is_symlink():
            continue
        for path in folder.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            if path.name in {f"{thread}.json" for thread in wanted} or (
                path.name.startswith("rollout-") and any(
                    path.name.endswith(f"-{thread}.jsonl") for thread in wanted)
            ):
                try:
                    path.unlink()
                except OSError:
                    pass


def get_codex_binding(db: Session, session_id: UUID, *, lock: bool = False) -> RuntimeSessionBindingRecord | None:
    """读取当前线程。替换前可在平台事务中锁定旧记录。"""
    query = select(RuntimeSessionBindingRecord).where(
        RuntimeSessionBindingRecord.session_id == session_id,
        RuntimeSessionBindingRecord.runtime_type == CODEX_RUNTIME_TYPE,
        RuntimeSessionBindingRecord.runtime_scope == CODEX_BINDING_SCOPE,
    )
    return db.scalar(query.with_for_update() if lock else query)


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
    """Drop stored Codex thread bindings (for example after transcript rewind)."""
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
                "confirmed": (source_binding.recovery_capabilities or {}).get("confirmed"),
            },
            created_at=now,
            updated_at=now,
        )
    )

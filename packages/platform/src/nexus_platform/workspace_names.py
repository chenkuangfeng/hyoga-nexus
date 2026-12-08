"""Stable directory names for workspace trees (openspec 2026-12-08-workspace-agent-layout).

Tenant, agent, and user directory names are derived from display names without embedding UUIDs,
disambiguated with ``-2``, ``-3``, ... within their owning scope. Session directory names combine the
sanitized title with the session UUID (``<title>-<session_id>``) so directories remain human-readable
while mapping directly to ``sessions.id``. All names are persisted in the database so later renames
never orphan on-disk workspaces or break active container mounts.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nexus_platform.persistence.models import AgentRecord, SessionRecord, TenantRecord, UserRecord

MAX_BASE_LENGTH = 64
_UNSAFE = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*\s]+')
_DASHES = re.compile(r'-{2,}')
_WINDOWS_RESERVED = frozenset({
    'con', 'prn', 'aux', 'nul',
    *(f'com{i}' for i in range(1, 10)),
    *(f'lpt{i}' for i in range(1, 10)),
})
_LAYOUT_RESERVED = frozenset({
    'runtime', 'artifacts', 'tenants', 'agents', 'users', 'sessions',
    'skills', 'data', 'home', 'workspace', 'outputs', 'drafts', 'tmp',
})


@dataclass(frozen=True)
class WorkspaceDirs:
    """Persisted directory names along ``tenants/<tenant>/agents/<agent>/users/<user>/sessions/<session>``."""

    tenant: str
    agent: str
    user: str
    session: str


def sanitize_dir_name(raw: str | None, fallback: str) -> str:
    """Turn a display name into a portable, safe single path segment (no UUID suffix)."""
    text = unicodedata.normalize('NFKC', (raw or '').strip())
    text = _UNSAFE.sub('-', text)
    text = _DASHES.sub('-', text).strip('.-')
    if len(text) > MAX_BASE_LENGTH:
        text = text[:MAX_BASE_LENGTH].rstrip('.-')
    if not text or text.lower() in _WINDOWS_RESERVED or text.lower() in _LAYOUT_RESERVED:
        return fallback
    return text


def _allocate(db: Session, row: object, base: str, existing_query) -> str:
    """Assign and persist a unique ``workspace_dir_name`` for ``row``, retrying on concurrent collisions."""
    current = getattr(row, 'workspace_dir_name', None)
    if current:
        return current
    taken = {name for name in db.scalars(existing_query) if name}
    suffix = 1
    while True:
        candidate = base if suffix == 1 else f'{base}-{suffix}'
        suffix += 1
        if candidate in taken:
            continue
        try:
            with db.begin_nested():
                row.workspace_dir_name = candidate
                db.flush()
            return candidate
        except IntegrityError:
            taken.add(candidate)


def ensure_tenant_dir(db: Session, tenant: TenantRecord) -> str:
    """Ensure ``tenant.workspace_dir_name`` is populated and globally unique."""
    if tenant.workspace_dir_name:
        return tenant.workspace_dir_name
    base = sanitize_dir_name(tenant.name, 'tenant')
    return _allocate(db, tenant, base, select(TenantRecord.workspace_dir_name).where(TenantRecord.id != tenant.id))


def ensure_agent_dir(db: Session, agent: AgentRecord) -> str:
    """Ensure ``agent.workspace_dir_name`` is populated and unique within its tenant."""
    if agent.workspace_dir_name:
        return agent.workspace_dir_name
    base = sanitize_dir_name(agent.name, 'agent')
    return _allocate(db, agent, base, select(AgentRecord.workspace_dir_name).where(
        AgentRecord.tenant_id == agent.tenant_id, AgentRecord.id != agent.id))


def ensure_user_dir(db: Session, user: UserRecord) -> str:
    """Ensure ``user.workspace_dir_name`` is populated and globally unique."""
    if user.workspace_dir_name:
        return user.workspace_dir_name
    email_local = user.email.split('@', 1)[0] if user.email else ''
    base = sanitize_dir_name(user.display_name or email_local, 'user')
    return _allocate(db, user, base, select(UserRecord.workspace_dir_name).where(UserRecord.id != user.id))


def ensure_session_dir(db: Session, session: SessionRecord) -> str:
    """Ensure ``session.workspace_dir_name`` is populated as ``<title>-<session_id>``."""
    if session.workspace_dir_name:
        return session.workspace_dir_name
    title = sanitize_dir_name(session.title, 'session')
    base = f'{title}-{session.id}'
    return _allocate(db, session, base, select(SessionRecord.workspace_dir_name).where(
        SessionRecord.tenant_id == session.tenant_id,
        SessionRecord.owner_user_id == session.owner_user_id,
        SessionRecord.id != session.id))


def resolve_workspace_dirs(db: Session, *, tenant_id: UUID, agent_id: UUID, user_id: UUID,
                           session_id: UUID) -> WorkspaceDirs:
    """Resolve (and lazily persist) the stable directory names for one session execution."""
    tenant = db.get(TenantRecord, tenant_id)
    agent = db.get(AgentRecord, agent_id)
    user = db.get(UserRecord, user_id)
    session = db.get(SessionRecord, session_id)
    return WorkspaceDirs(
        tenant=ensure_tenant_dir(db, tenant) if tenant is not None else 'tenant',
        agent=ensure_agent_dir(db, agent) if agent is not None else 'agent',
        user=ensure_user_dir(db, user) if user is not None else 'user',
        session=ensure_session_dir(db, session) if session is not None else f'session-{session_id}',
    )

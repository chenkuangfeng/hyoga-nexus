"""Run-scoped ephemeral Bearer tokens for exposing stateless read-only platform MCP tools to external runtimes.

No extra database migration is needed: a 256-bit random ``nxr_<secret>`` token is issued when an
external Runtime Run starts, and only its SHA-256 digest plus the Run's authorized read-only tool
allowlist and knowledge-base scope are stored in ``NativeRunStateRecord.progress["mcp_bridge"]``.

Across both ``split`` (multi-process API + worker) and ``embedded`` modes:
- ``/mcp/{run_id}`` validates ``Authorization: Bearer nxr_<secret>`` against the database row;
- Every call verifies that ``run.status`` is actively leased (``running`` or ``waiting_approval``),
  not cancelled, and that the Run's principal remains an active member of the tenant;
- When the Run enters any terminal state (or revokes the bridge in ``finally``), the token stops
  working immediately.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Iterable
from uuid import UUID

from sqlalchemy.orm import Session

from nexus_platform.errors import PlatformError
from nexus_platform.identity.service import require_membership, require_tenant
from nexus_platform.persistence.models import NativeRunStateRecord, RunRecord, UserRecord

from .common import READ_ONLY_TOOL_NAMES
from .stateless import EndpointScope

RUN_TOKEN_PREFIX = "nxr_"
_BRIDGE_STATE_KEY = "mcp_bridge"
_ACTIVE_RUN_STATUSES = ("running", "waiting_approval")


def _sha256_hex(token: str) -> str:
    return hashlib.sha256(token.encode("ascii", errors="strict")).hexdigest()


def issue_run_mcp_token(
    db: Session,
    run_id: UUID,
    *,
    allowlist: Iterable[str],
    kb_ids: Iterable[str] = (),
) -> str:
    """Generate a single-Run MCP bearer token and persist its SHA-256 hash on the Run state row."""
    filtered_tools = sorted(name for name in set(allowlist) if name in READ_ONLY_TOOL_NAMES)
    normalized_kbs = sorted({str(UUID(str(kb_id))) for kb_id in kb_ids if str(kb_id).strip()})
    raw_token = RUN_TOKEN_PREFIX + secrets.token_urlsafe(32)
    token_hash = _sha256_hex(raw_token)

    db.flush()
    state = db.get(NativeRunStateRecord, run_id)
    if state is None:
        state = NativeRunStateRecord(run_id=run_id, progress={})
        db.add(state)
    progress = dict(state.progress or {})
    progress[_BRIDGE_STATE_KEY] = {
        "token_hash": token_hash,
        "allowlist": filtered_tools,
        "kb_ids": normalized_kbs,
    }
    state.progress = progress
    return raw_token


def revoke_run_mcp_token(db: Session, run_id: UUID) -> None:
    """Remove the ``mcp_bridge`` digest from a Run's progress state."""
    db.flush()
    state = db.get(NativeRunStateRecord, run_id)
    if state is None or not isinstance(state.progress, dict) or _BRIDGE_STATE_KEY not in state.progress:
        return
    progress = dict(state.progress)
    progress.pop(_BRIDGE_STATE_KEY, None)
    state.progress = progress


def resolve_run_mcp_token(db: Session, run_id: UUID, token: str) -> EndpointScope | None:
    """Validate a ``nxr_`` bearer token for ``/mcp/{run_id}`` and build its principal-scoped ``EndpointScope``."""
    if not token or not token.startswith(RUN_TOKEN_PREFIX):
        return None
    try:
        candidate_hash = _sha256_hex(token)
    except UnicodeEncodeError:
        return None

    run = db.get(RunRecord, run_id)
    if run is None or run.status not in _ACTIVE_RUN_STATUSES or run.cancel_requested_at is not None:
        return None
    db.flush()
    state = db.get(NativeRunStateRecord, run_id)
    if state is None or not isinstance(state.progress, dict):
        return None
    bridge = state.progress.get(_BRIDGE_STATE_KEY)
    if not isinstance(bridge, dict):
        return None
    expected_hash = bridge.get("token_hash")
    if not isinstance(expected_hash, str) or not expected_hash:
        return None
    if not hmac.compare_digest(expected_hash, candidate_hash):
        return None

    user = db.get(UserRecord, run.principal_id)
    if user is None or user.status != "active":
        return None
    try:
        require_tenant(db, run.tenant_id)
        require_membership(db, run.tenant_id, run.principal_id)
    except PlatformError:
        return None

    raw_tools = bridge.get("allowlist")
    allowlist = frozenset(
        name for name in (raw_tools if isinstance(raw_tools, list) else ())
        if isinstance(name, str) and name in READ_ONLY_TOOL_NAMES
    )
    raw_kbs = bridge.get("kb_ids")
    kb_uuids: list[UUID] = []
    if isinstance(raw_kbs, list):
        for item in raw_kbs:
            try:
                kb_uuids.append(UUID(str(item)))
            except (ValueError, TypeError):
                continue

    return EndpointScope(
        tenant_id=run.tenant_id,
        owner_id=run.principal_id,
        kb_ids=tuple(kb_uuids),
        allowlist=allowlist,
    )

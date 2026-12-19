"""Codex runtime modes: write ``budgets.codex.mode`` and retire legacy instruction overrides.

Every Codex agent becomes either ``original`` or ``custom``. Agents with platform bindings or a
non-empty role prompt are ``custom``; all others are ``original``. Legacy keys
(``instruction_mode``, ``startup_timeout_seconds``, ``strict_isolation``, ``network_access``) are
removed. Codex Runs left queued or waiting before the upgrade are terminalized as
``runtime_unavailable`` because the legacy protocol cannot be replayed.

Revision ID: b2c3d4e5f6a7
Revises: e918c75d4a36
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from alembic import op
import sqlalchemy as sa

revision = "b2c3d4e5f6a7"
down_revision = "e918c75d4a36"
branch_labels = depends_on = None

LEGACY_KEYS = ("instruction_mode", "startup_timeout_seconds", "strict_isolation", "network_access")
CODEX_BINDING_KINDS = ("tool", "skill", "knowledge_base", "mcp_service")
ACTIVE_RUN_STATUSES = ("queued", "running", "waiting_input", "waiting_approval")


def _json(value: Any) -> dict:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, (str, bytes, bytearray)):
        import json
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _effective_mode(budgets: dict, instructions: str, bound: bool) -> str:
    codex = budgets.get("codex")
    old_mode = codex.get("instruction_mode") if isinstance(codex, dict) else None
    if bound or (isinstance(instructions, str) and instructions.strip()):
        return "custom"
    # ``minimal`` / ``empty`` existed only to suppress CLI defaults; without bindings or a role
    # prompt they map to the native default experience.
    return "original" if old_mode in (None, "default", "minimal", "empty") else "custom"


def upgrade() -> None:
    bind = op.get_bind()
    metadata = sa.MetaData()
    agents = sa.Table("agents", metadata, autoload_with=bind)
    bindings = sa.Table("agent_resource_bindings", metadata, autoload_with=bind)
    runs = sa.Table("runs", metadata, autoload_with=bind)
    outbox = sa.Table("outbox_records", metadata, autoload_with=bind)
    now = datetime.now(timezone.utc)

    bound_ids = {
        row[0] for row in bind.execute(
            sa.select(bindings.c.agent_id).where(bindings.c.kind.in_(CODEX_BINDING_KINDS)).distinct()
        )
    }
    for agent_id, instructions, budgets in bind.execute(
            sa.select(agents.c.id, agents.c.instructions, agents.c.budgets)
            .where(agents.c.runtime_type == "codex")):
        current = _json(budgets)
        mode = _effective_mode(current, instructions or "", agent_id in bound_ids)
        codex = current.get("codex") if isinstance(current.get("codex"), dict) else {}
        codex = {key: value for key, value in codex.items() if key not in LEGACY_KEYS}
        codex["mode"] = mode
        current["codex"] = codex
        bind.execute(agents.update().where(agents.c.id == agent_id).values(budgets=current))

    # 旧协议在途 Run 无法安全恢复；升级前应由运维排空，残留项在此终止且不重放。
    for run_id, snapshot in bind.execute(
            sa.select(runs.c.id, runs.c.config_snapshot).where(runs.c.status.in_(ACTIVE_RUN_STATUSES))):
        config = _json(snapshot)
        if config.get("runtime_type") != "codex":
            continue
        bind.execute(runs.update().where(runs.c.id == run_id).values(
            status="failed", error_code="runtime_unavailable",
            error_details={"reason": "runtime_unavailable"},
            lease_owner=None, lease_until=None, ended_at=now,
        ))
        bind.execute(outbox.update().where(outbox.c.run_id == run_id).values(
            completed_at=now, lease_owner=None, lease_until=None,
            last_error="runtime_unavailable",
        ))


def downgrade() -> None:
    bind = op.get_bind()
    metadata = sa.MetaData()
    agents = sa.Table("agents", metadata, autoload_with=bind)
    for agent_id, budgets in bind.execute(
            sa.select(agents.c.id, agents.c.budgets).where(agents.c.runtime_type == "codex")):
        current = _json(budgets)
        codex = current.get("codex") if isinstance(current.get("codex"), dict) else {}
        mode = codex.pop("mode", "original")
        codex["instruction_mode"] = "empty" if mode == "custom" else "default"
        current["codex"] = codex
        bind.execute(agents.update().where(agents.c.id == agent_id).values(budgets=current))

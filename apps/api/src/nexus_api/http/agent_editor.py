"""Agent editor endpoints: tool catalog, archive (soft delete) and copy.

Reference: WeKnora ``GET /agents/tools``, ``DELETE /agents/:id`` and ``POST /agents/:id/copy``
(``internal/handler/custom_agent.go``), rewritten for Nexus spaces, drafts and grants
(openspec ``2026-11-05-weknora-agent-tool-model-settings``).
"""
from __future__ import annotations

from dataclasses import asdict
from uuid import UUID

from fastapi import APIRouter, Depends, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_api.dependencies.platform import get_database_session, get_principal
from nexus_api.http.platform import agent_view
from nexus_api.schemas.platform import AgentView
from nexus_core.platform import Principal
from nexus_platform.agents import service as agents
from nexus_platform.identity.service import require_membership, require_tenant, resolve_user
from nexus_platform.persistence.database import read_transaction
from nexus_platform.persistence.models import PlatformResourceRecord
from nexus_platform.tenants.service import ADMIN_ROLES

router = APIRouter(prefix="/api/v1/tenants/{tenant_id}", tags=["Agent editor"])

#: Codex 0.178 默认提供给模型的工具，仅供编辑器只读展示，不能绑定为平台工具。
#: 命令与终端会话由统一执行器提供，文件修改也经 ``exec_command`` 运行 ``apply_patch``；
#: 访问级别只收紧命令限制与审批，不改变这份默认清单。
CODEX_NATIVE_TOOLS: tuple[dict[str, str], ...] = (
    {"name": "exec_command", "kind": "command"},
    {"name": "write_stdin", "kind": "command"},
    {"name": "view_image", "kind": "read"},
    {"name": "list_mcp_resources", "kind": "read"},
    {"name": "list_mcp_resource_templates", "kind": "read"},
    {"name": "read_mcp_resource", "kind": "read"},
    {"name": "list_agent_models", "kind": "read"},
)


class AgentCopyInput(BaseModel):
    """Optional name of the copy; defaults to the source name with a copy suffix."""

    name: str | None = Field(default=None, max_length=160)


@router.get("/agent-tools")
def agent_tools(tenant_id: UUID, principal: Principal = Depends(get_principal),
                db: Session = Depends(get_database_session)):
    """Return the builtin tools an agent may bind, with the space's enablement state.

    Any member may read the catalog; non-members get 404. Builtin tools are registered under the system space
    and assignable in every space, so ``enabled_in_tenant`` is true for all of them unless the space switched one
    off (``disabled``) — "enabled" here means assignable, not that an agent uses it. A tool the space registered
    itself also counts. ``builtin`` marks tools that come from the system space. ``default_tools`` is the caller's
    Native preference for new agents. Listing a tool grants nothing: binding and per-call checks still apply.
    """
    from nexus_core.platform import SYSTEM_TENANT_ID
    from nexus_core.native.public_tools import BASE, CATALOG_ACTIONS, INTERNAL
    from nexus_tools.builtins.catalog import GROUP_ORDER, builtin_catalog, group_catalog
    from nexus_platform.system import disabled_builtins
    from nexus_platform.runs.tool_gates import deployment_gate_facts, sandbox_profiles, unavailable_groups
    from nexus_platform.runs.settings import view as native_preferences
    with read_transaction(db):
        user = resolve_user(db, principal)
        require_tenant(db, tenant_id)
        membership = require_membership(db, tenant_id, user.id)
        enabled = set(db.scalars(select(PlatformResourceRecord.resource_id).where(
            PlatformResourceRecord.tenant_id == tenant_id, PlatformResourceRecord.kind == "tool",
            PlatformResourceRecord.version_id == "v1", PlatformResourceRecord.active.is_(True))))
        builtin = set(db.scalars(select(PlatformResourceRecord.resource_id).where(
            PlatformResourceRecord.tenant_id == SYSTEM_TENANT_ID, PlatformResourceRecord.kind == "tool",
            PlatformResourceRecord.version_id == "v1", PlatformResourceRecord.active.is_(True))))
        off = {resource_id for kind, resource_id in disabled_builtins(db, tenant_id) if kind == "tool"}
        enabled = enabled | (builtin - off)
        preferences = native_preferences(db, user.id, tenant_id)
        default_tools = list(preferences["settings"]["behavior"]["enabled_tools"])
        if not preferences["version"] and not default_tools:
            default_tools = list(dict.fromkeys(
                op for key in BASE for op in CATALOG_ACTIONS[key].values() if op in enabled
            ))
    from nexus_platform.configuration import CodexSettings, DatabaseConfigurationError, codex_settings
    from nexus_platform.skills.codex import authoring_tools

    try:
        settings = codex_settings()
    except DatabaseConfigurationError:
        # 外部运行时配置损坏不应阻止编辑 Native 智能体。
        settings = CodexSettings()
    from nexus_platform.mcp.common import RUN_OPERATIONS, RUN_WRITES
    from nexus_core.runtime import RuntimeFault
    from nexus_runtimes.adapters.codex.prompt import tool_guidelines
    custom_available = settings.enabled
    if custom_available:
        try:
            tool_guidelines()
        except RuntimeFault:
            custom_available = False
    dynamic = authoring_tools(tenant_id, settings)
    return {
        "catalog_version": 2,
        "public_tools": [{"name": name, "tier": "base" if name in BASE else "scenario",
                          "actions": actions} for name, actions in CATALOG_ACTIONS.items()],
        "internal_operations": list(INTERNAL),
        "codex": {
            "operations": sorted(RUN_OPERATIONS), "writes": sorted(RUN_WRITES),
            "native_tools": [dict(tool) for tool in CODEX_NATIVE_TOOLS],
            "custom_mode": custom_available,
            "isolated_skills": settings.isolated_skills,
            "authoring_tools": sorted(dynamic), "mcp_configured": settings.enabled,
            "startup_timeout_seconds": settings.startup_timeout_seconds,
            "strict_isolation": settings.strict_isolation, "network_access": settings.network_access,
        },
        "tools": [asdict(entry) | {"enabled_in_tenant": entry.name in enabled, "builtin": entry.name in builtin,
                                   "disabled": entry.name in off} for entry in builtin_catalog()],
        "groups": list(GROUP_ORDER),
        # Per-group switch metadata for the editor: `available` is the deployment-side layer (sandbox accepted,
        # search backend configured...), `reason` its stable code; `default_enabled` is the agent-side default.
        "group_info": [info | {"available": info["id"] not in reasons, "reason": reasons.get(info["id"], "")}
                       for info in group_catalog() for reasons in [unavailable_groups(deployment_gate_facts(db))]],
        # Profiles the operator defined; an agent picks one by name in `sandbox_profile` (empty: the default).
        "sandbox_profiles": sandbox_profiles(db),
        "default_tools": default_tools,
        "can_enable_tools": membership.role in ADMIN_ROLES,
    }


@router.delete("/agents/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_agent(tenant_id: UUID, agent_id: UUID, principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_database_session)) -> Response:
    """Archive an agent: hidden from lists and new sessions; existing session history stays readable."""
    agents.archive_agent(db, principal, tenant_id, agent_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/agents/{agent_id}/copy", response_model=AgentView, status_code=status.HTTP_201_CREATED)
def copy_agent(tenant_id: UUID, agent_id: UUID, body: AgentCopyInput | None = None,
               principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    """Copy the agent's draft into a new unpublished agent; shares and versions are not copied."""
    if body is not None and body.name and body.name.strip():
        name = body.name.strip()
    else:
        with db.begin():
            source, _ = agents.get_agent(db, tenant_id, agent_id)
            name = f"{source.name} (copy)"
    row = agents.copy_agent(db, principal, tenant_id, agent_id, name=name)
    _, bindings = agents.get_agent(db, tenant_id, row.id)
    return agent_view(row, bindings, user_id=row.created_by, can_maintain=True)

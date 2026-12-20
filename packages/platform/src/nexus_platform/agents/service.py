from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_core.platform import GLOBAL_BUILTIN_KINDS, SYSTEM_TENANT_ID, Principal, new_id, utc_now
from nexus_platform.errors import Conflict, Forbidden, InvalidConfiguration, NotFound
from nexus_platform.identity.service import require_membership, require_tenant, resolve_user
from nexus_platform.models.service import clean_public_options
from nexus_platform.models.provider_settings import authorize_model
from nexus_platform.persistence.models import (
    AgentRecord,
    CredentialReferenceRecord,
    KnowledgeBaseRecord,
    ModelProfileRecord,
    PlatformResourceRecord,
    ResourceBindingRecord,
    SkillVersionRecord,
)
from nexus_platform.agents.access import (
    ENTERPRISE, FULL_ROLES, MANAGE_ENTERPRISE_AGENTS, OWNERSHIPS, PERSONAL, require_agent_permission,
)
from nexus_platform.authz.permissions import require_api_permission
from nexus_platform.tenants.policies import require_self_build
from nexus_platform.authz.audit import audit
from nexus_platform.authz.resources import authorize_resource
from nexus_platform.agents.generation import validate_generation, validate_runtime_overrides
from nexus_memory.switches import validate_agent_budget as validate_memory_budget


#: Soft-deleted agents (proposal 2026-11-05 decision 2): hidden, not editable, cannot start Runs.
ARCHIVED = "archived"


def _validate_agent_configuration(
    session: Session,
    tenant_id: UUID,
    user_id: UUID,
    agent: AgentRecord,
    model_profile: ModelProfileRecord,
    binding_rows: list[ResourceBindingRecord],
) -> None:
    """Validate runtime policy, model/credential grants, resource grants and dependencies."""
    if agent.runtime_type not in ("native", "codex"):
        raise InvalidConfiguration("Only native and codex runtimes are supported")
    behavior = (agent.budgets or {}).get("behavior")
    if isinstance(behavior, dict):
        from nexus_core.native import NativePolicy
        try:
            policy = NativePolicy(**behavior)
        except (TypeError, ValueError) as exc:
            raise InvalidConfiguration(f"Runtime behavior settings are invalid: {exc}") from None
        if policy.compaction_model_profile_id:
            authorize_model(session, tenant_id, user_id, UUID(policy.compaction_model_profile_id))
        if policy.vision_model_profile_id:
            authorize_model(session, tenant_id, user_id, UUID(policy.vision_model_profile_id))
    memory = (agent.budgets or {}).get('memory')
    if isinstance(memory, dict) and memory.get('capture_enabled') and memory.get('capture_model_id'):
        capture_profile = verify_model_profile(session, tenant_id, UUID(str(memory['capture_model_id'])))
        if capture_profile.model_type != 'chat':
            raise InvalidConfiguration('Memory capture requires a chat model')
        authorize_model(session, tenant_id, user_id, capture_profile.id)
    if model_profile.credential_reference_id:
        credential = session.get(CredentialReferenceRecord, model_profile.credential_reference_id)
        if credential is None or credential.tenant_id != tenant_id or credential.status != "active":
            raise InvalidConfiguration("Credential reference is unavailable")
    for binding in binding_rows:
        authorize_resource(
            session, tenant_id, binding.kind, binding.resource_id,
            source_tenant_id=binding.source_tenant_id,
            resource_version_id=binding.resource_version_id, permission="use",
        )
    if agent.runtime_type == "codex":
        _validate_codex_bindings(session, binding_rows, tenant_id)
        behavior = (agent.budgets or {}).get("behavior") or {}
        if any(row.kind == "tool" and row.resource_id == "run_skill" for row in binding_rows):
            if behavior.get("tool_access", "standard") != "standard" or not behavior.get("skill_scripts", True):
                raise InvalidConfiguration("codex_unsupported_tool:run_skill")
            if not any(row.kind == "skill" and session.get(SkillVersionRecord, UUID(row.resource_version_id)).scripts
                       for row in binding_rows):
                raise InvalidConfiguration("codex_script_skill_required")
    check_skill_dependencies(session, tenant_id, binding_rows, runtime_type=agent.runtime_type)
    check_knowledge_dependencies(binding_rows)
    check_knowledge_ownership(session, agent, [binding_snapshot(row) for row in binding_rows])
    check_binding_scope(session, agent)


def create_agent(
    session: Session,
    principal: Principal,
    tenant_id: UUID,
    *,
    name: str,
    description: str,
    runtime_type: str,
    instructions: str,
    model_profile_id: UUID,
    budgets: dict[str, Any],
    bindings: list[dict[str, Any]],
    ownership: str = PERSONAL,
    _source_budgets: dict[str, Any] | None = None,
) -> AgentRecord:
    """Create an active agent directly usable for sessions and runs.

    ``ownership`` is decided by the entry point, never by the request body: the workspace creates ``personal``
    agents (allowed by the enterprise policy ``self_build_agents``), the enterprise admin API creates ``enterprise``
    agents (needs ``enterprise_agents:manage``).
    """
    if ownership not in OWNERSHIPS:
        raise ValueError("Unknown agent ownership")
    now = utc_now()
    clean_public_options(budgets, "budgets")
    validate_generation(budgets)
    validate_runtime_overrides(budgets)
    validate_memory_budget(budgets)
    from nexus_platform.agents.codex import normalize_codex_configuration, preserve_codex_limits
    instructions, budgets, bindings = normalize_codex_configuration(
        runtime_type=runtime_type, instructions=instructions, budgets=budgets, bindings=bindings
    )
    budgets = preserve_codex_limits(budgets, _source_budgets)
    clean_public_options(instructions, "instructions")
    clean_public_options(description, "description")
    name = name.strip()
    if not name or not runtime_type.strip():
        raise ValueError("Agent name and runtime type must not be empty")
    with session.begin():
        user = resolve_user(session, principal)
        require_tenant(session, tenant_id)
        require_membership(session, tenant_id, user.id)
        if ownership == ENTERPRISE:
            require_api_permission(session, tenant_id, user.id, MANAGE_ENTERPRISE_AGENTS)
        else:
            require_self_build(session, tenant_id, user.id)
        model_profile = verify_model_profile(session, tenant_id, model_profile_id)
        authorize_model(session, tenant_id, user.id, model_profile.id)
        agent = AgentRecord(
            id=new_id(), tenant_id=tenant_id, name=name, description=description.strip(),
            status="active", ownership=ownership, runtime_type=runtime_type, instructions=instructions,
            model_profile_id=model_profile.id, budgets=budgets,
            created_by=user.id, created_at=now, updated_at=now,
        )
        session.add(agent)
        session.flush()
        binding_rows = replace_bindings(session, agent, bindings)
        session.flush()
        _validate_agent_configuration(session, tenant_id, user.id, agent, model_profile, binding_rows)
        audit(session, tenant_id, user.id, "agent.created", "agent", str(agent.id), {"ownership": ownership})
    return agent


def update_agent(
    session: Session,
    principal: Principal,
    tenant_id: UUID,
    agent_id: UUID,
    *,
    name: str,
    description: str,
    runtime_type: str,
    instructions: str,
    model_profile_id: UUID,
    budgets: dict[str, Any],
    bindings: list[dict[str, Any]],
) -> AgentRecord:
    """Update an active agent in place; new configuration takes effect immediately on subsequent Runs."""
    now = utc_now()
    clean_public_options(budgets, "budgets")
    validate_generation(budgets)
    validate_runtime_overrides(budgets)
    validate_memory_budget(budgets)
    from nexus_platform.agents.codex import normalize_codex_configuration, preserve_codex_limits
    instructions, budgets, bindings = normalize_codex_configuration(
        runtime_type=runtime_type, instructions=instructions, budgets=budgets, bindings=bindings
    )
    clean_public_options(instructions, "instructions")
    clean_public_options(description, "description")
    name = name.strip()
    if not name or not runtime_type.strip():
        raise ValueError("Agent name and runtime type must not be empty")
    with session.begin():
        user = resolve_user(session, principal)
        require_tenant(session, tenant_id)
        require_membership(session, tenant_id, user.id)
        agent = session.scalar(
            select(AgentRecord).where(
                AgentRecord.id == agent_id, AgentRecord.tenant_id == tenant_id
            ).with_for_update()
        )
        if agent is None or agent.status == ARCHIVED:
            raise NotFound("Agent not found")
        require_agent_permission(session, tenant_id, user.id, agent, "edit")
        budgets = preserve_codex_limits(budgets, agent.budgets)
        model_profile = verify_model_profile(session, tenant_id, model_profile_id)
        authorize_model(session, tenant_id, user.id, model_profile.id)
        agent.name = name
        agent.description = description.strip()
        agent.runtime_type = runtime_type
        agent.instructions = instructions
        agent.model_profile_id = model_profile.id
        agent.budgets = budgets
        agent.status = "active"
        agent.updated_at = now
        binding_rows = replace_bindings(session, agent, bindings)
        session.flush()
        _validate_agent_configuration(session, tenant_id, user.id, agent, model_profile, binding_rows)
        audit(session, tenant_id, user.id, "agent.updated", "agent", str(agent.id))
    return agent


def get_agent(session: Session, tenant_id: UUID, agent_id: UUID):
    """Return a non-archived agent and its bindings; archived agents report NotFound."""
    agent = session.scalar(
        select(AgentRecord).where(AgentRecord.id == agent_id, AgentRecord.tenant_id == tenant_id)
    )
    if agent is None or agent.status == ARCHIVED:
        raise NotFound("Agent not found")
    bindings = list(
        session.scalars(select(ResourceBindingRecord).where(ResourceBindingRecord.agent_id == agent.id))
    )
    return agent, bindings


def list_agents(session: Session, tenant_id: UUID) -> list[AgentRecord]:
    """List the space's agents in creation order, excluding archived ones."""
    return list(
        session.scalars(
            select(AgentRecord).where(
                AgentRecord.tenant_id == tenant_id, AgentRecord.status != ARCHIVED
            ).order_by(AgentRecord.created_at)
        )
    )


def archive_agent(session: Session, principal: Principal, tenant_id: UUID, agent_id: UUID) -> None:
    """Soft-delete an agent (reference: WeKnora agent deletion; Nexus keeps history).

    Requires ``agents:write`` and the agent's ``manage`` permission. The agent disappears from lists
    and new sessions; existing sessions keep their messages but cannot submit new Runs.
    """
    with session.begin():
        user = resolve_user(session, principal)
        require_tenant(session, tenant_id)
        require_membership(session, tenant_id, user.id)
        agent = session.scalar(
            select(AgentRecord).where(
                AgentRecord.id == agent_id, AgentRecord.tenant_id == tenant_id
            ).with_for_update()
        )
        if agent is None or agent.status == ARCHIVED:
            raise NotFound("Agent not found")
        require_agent_permission(session, tenant_id, user.id, agent, "manage")
        require_api_permission(session, tenant_id, user.id, "agents:write")
        agent.status = ARCHIVED
        agent.updated_at = utc_now()
        audit(session, tenant_id, user.id, "agent.archived", "agent", str(agent.id))


def copy_agent(session: Session, principal: Principal, tenant_id: UUID, agent_id: UUID, *, name: str) -> AgentRecord:
    """Copy an agent into a new active agent created by the caller.

    The copy keeps the source's ownership. Shares and grants are not copied. Every binding and the
    model are re-authorized for the caller, so a copy never widens access.
    """
    with session.begin():
        user = resolve_user(session, principal)
        require_tenant(session, tenant_id)
        require_membership(session, tenant_id, user.id)
        source = session.scalar(
            select(AgentRecord).where(AgentRecord.id == agent_id, AgentRecord.tenant_id == tenant_id)
        )
        if source is None or source.status == ARCHIVED:
            raise NotFound("Agent not found")
        require_agent_permission(session, tenant_id, user.id, source, "edit")
        bindings = [binding_snapshot(row) for row in session.scalars(
            select(ResourceBindingRecord).where(ResourceBindingRecord.agent_id == source.id)
        )]
        model_id = source.model_profile_id
        ownership = source.ownership
        runtime_type, instructions = source.runtime_type, source.instructions
        description, budgets = source.description, dict(source.budgets or {})
    for binding in bindings:
        binding["source_tenant_id"] = UUID(binding["source_tenant_id"])
    if model_id is None:
        raise InvalidConfiguration("Agent must reference a model profile")
    return create_agent(
        session, principal, tenant_id, name=name[:160], description=description, runtime_type=runtime_type,
        instructions=instructions, model_profile_id=model_id, budgets=budgets, bindings=bindings,
        ownership=ownership, _source_budgets=budgets,
    )


def verify_model_profile(session: Session, tenant_id: UUID, profile_id: UUID) -> ModelProfileRecord:
    row = session.scalar(
        select(ModelProfileRecord).where(
            ModelProfileRecord.tenant_id == tenant_id,
            ModelProfileRecord.id == profile_id,
        )
    )
    if row is None:
        raise NotFound("Model profile not found")
    return row


def replace_bindings(session: Session, agent: AgentRecord, bindings: list[dict[str, Any]]) -> list[ResourceBindingRecord]:
    existing_rows = list(session.scalars(
        select(ResourceBindingRecord).where(ResourceBindingRecord.agent_id == agent.id)
    ))
    existing_by_key: dict[tuple[str, str, str, str], ResourceBindingRecord] = {
        (row.kind, row.resource_id, row.resource_version_id, str(row.source_tenant_id)): row
        for row in existing_rows
    }
    seen: set[tuple[str, str, str, str]] = set()
    kept: list[ResourceBindingRecord] = []
    for raw in bindings:
        kind = str(raw["kind"]).strip()
        resource_id = str(raw["resource_id"]).strip()
        source_tenant_id = UUID(str(raw["source_tenant_id"]))
        version_id = str(raw.get("resource_version_id") or "")
        source_tenant_id = builtin_source(session, kind, resource_id, version_id, source_tenant_id)
        if kind == "skill" and resource_id == "skill-creator" and source_tenant_id == SYSTEM_TENANT_ID:
            continue
        key = (kind, resource_id, version_id, str(source_tenant_id))
        if key in seen:
            raise Conflict("Duplicate agent resource binding")
        seen.add(key)
        config = clean_public_options(raw.get("config", {}), "binding_config")
        current = existing_by_key.get(key)
        if current is not None:
            current.binding_config = config
            kept.append(current)
        else:
            row = ResourceBindingRecord(
                id=new_id(), agent_id=agent.id, kind=kind, resource_id=resource_id,
                resource_version_id=version_id, source_tenant_id=source_tenant_id,
                binding_config=config,
            )
            session.add(row)
            kept.append(row)
    for key, row in existing_by_key.items():
        if key not in seen:
            session.delete(row)
    return kept


def builtin_source(session: Session, kind: str, resource_id: str, version_id: str, source_tenant_id: UUID) -> UUID:
    """Point a binding of a builtin skill or tool at the system space."""
    if kind not in GLOBAL_BUILTIN_KINDS or source_tenant_id == SYSTEM_TENANT_ID:
        return source_tenant_id
    own = session.scalar(select(PlatformResourceRecord.id).where(
        PlatformResourceRecord.tenant_id == source_tenant_id, PlatformResourceRecord.kind == kind,
        PlatformResourceRecord.resource_id == resource_id, PlatformResourceRecord.version_id == version_id,
        PlatformResourceRecord.active.is_(True)).limit(1))
    if own is not None:
        return source_tenant_id
    builtin = session.scalar(select(PlatformResourceRecord.id).where(
        PlatformResourceRecord.tenant_id == SYSTEM_TENANT_ID, PlatformResourceRecord.kind == kind,
        PlatformResourceRecord.resource_id == resource_id, PlatformResourceRecord.version_id == version_id,
        PlatformResourceRecord.active.is_(True)).limit(1))
    return SYSTEM_TENANT_ID if builtin is not None else source_tenant_id


def _validate_codex_bindings(session: Session, bindings: list[ResourceBindingRecord], tenant_id: UUID) -> None:
    """Reject tool or skill bindings that exceed verified Codex runtime capabilities."""
    from nexus_platform.skills.codex import authoring_tools, unsupported_codex_capability
    from nexus_platform.mcp.common import RUN_OPERATIONS

    for binding in bindings:
        if binding.kind not in ("tool", "skill", "knowledge_base"):
            raise InvalidConfiguration(f"codex_unsupported_resource_kind:{binding.kind}")
        if (binding.kind == "tool" and binding.resource_id not in RUN_OPERATIONS
                and binding.resource_id not in authoring_tools(tenant_id)):
            raise InvalidConfiguration(f"codex_unsupported_tool:{binding.resource_id}")
        if binding.kind == "skill":
            try:
                version = session.get(SkillVersionRecord, UUID(binding.resource_version_id))
            except ValueError:
                version = None
            if version is None:
                raise InvalidConfiguration("skill_unavailable")
            if version.execution == "local":
                raise InvalidConfiguration("codex_unsupported_skill_execution:local")
            capability = unsupported_codex_capability(version.extra)
            if capability is not None:
                raise InvalidConfiguration(f"runtime_capability_unavailable:{capability}")


def check_skill_dependencies(
    session: Session,
    tenant_id: UUID,
    bindings: list[ResourceBindingRecord],
    *,
    runtime_type: str = "native",
) -> None:
    """Refuse to save when a bound skill needs a tool this agent does not bind."""
    from nexus_core.native import SANDBOX_TOOL_NAMES

    skill_rows = [binding for binding in bindings if binding.kind == "skill"]
    if not skill_rows:
        return
    bound_tools = {binding.resource_id for binding in bindings if binding.kind == "tool"}
    native_superseded = set(SANDBOX_TOOL_NAMES) if runtime_type == "codex" else set()
    for needed in ("load_skill", "read_skill_file"):
        if needed not in bound_tools:
            raise InvalidConfiguration(f"skill_dependency_missing:{needed}")
    for binding in skill_rows:
        try:
            version = session.get(SkillVersionRecord, UUID(binding.resource_version_id))
        except ValueError:
            version = None
        if version is None or version.tenant_id != binding.source_tenant_id:
            raise InvalidConfiguration("skill_unavailable")
        for tool in version.tools:
            if tool in native_superseded or (runtime_type == "codex" and tool == "run_skill"):
                continue
            if tool not in bound_tools:
                raise InvalidConfiguration(f"skill_dependency_missing:{tool}")


def check_knowledge_ownership(session: Session, agent: AgentRecord, bindings: list[dict[str, Any]]) -> None:
    """Keep agents from depending on someone else's personal knowledge base."""
    for raw in bindings:
        if str(raw.get("kind")) != "knowledge_base":
            continue
        try:
            kb = session.get(KnowledgeBaseRecord, UUID(str(raw.get("resource_id"))))
        except ValueError:
            continue
        if kb is None or kb.ownership != PERSONAL:
            continue
        if agent.ownership == ENTERPRISE or kb.created_by != agent.created_by or kb.tenant_id != agent.tenant_id:
            raise InvalidConfiguration(f"knowledge_binding_ownership:{kb.name}")


def agent_has_other_users(session: Session, agent: AgentRecord) -> bool:
    """True when someone besides the creator may use the agent: enterprise agents, role grants, shared spaces."""
    from nexus_platform.persistence.models import AgentAudienceRecord, AgentShareRecord, TenantAgentGrantRecord
    if agent.ownership == ENTERPRISE:
        return True
    if session.scalar(select(AgentAudienceRecord.id).where(AgentAudienceRecord.agent_id == agent.id).limit(1)):
        return True
    if session.scalar(select(TenantAgentGrantRecord.agent_id).where(
            TenantAgentGrantRecord.agent_id == agent.id).limit(1)) is not None:
        return True
    return session.scalar(select(AgentShareRecord.id).where(AgentShareRecord.agent_id == agent.id).limit(1)) is not None


def _bound_base_ids(session: Session, agent: AgentRecord) -> set[str]:
    return {row.resource_id for row in session.scalars(select(ResourceBindingRecord).where(
        ResourceBindingRecord.agent_id == agent.id, ResourceBindingRecord.kind == "knowledge_base"))}


def check_binding_scope(session: Session, agent: AgentRecord, *, other_users: bool | None = None,
                        broad_users: bool = False) -> None:
    """An agent others may use must not bind a base they could not read themselves."""
    from nexus_platform.authz.audiences import covered_by
    from nexus_platform.persistence.models import (AgentAudienceRecord, AgentShareRecord, KnowledgeBaseAudienceRecord,
                                                   TenantAgentGrantRecord)
    if not (agent_has_other_users(session, agent) if other_users is None else other_users):
        return
    broad = broad_users or session.scalar(select(TenantAgentGrantRecord.agent_id).where(
        TenantAgentGrantRecord.agent_id == agent.id).limit(1)) is not None or session.scalar(
        select(AgentShareRecord.id).where(AgentShareRecord.agent_id == agent.id).limit(1)) is not None
    audience = session.scalars(select(AgentAudienceRecord).where(AgentAudienceRecord.agent_id == agent.id)).all()
    for value in _bound_base_ids(session, agent):
        try:
            kb = session.get(KnowledgeBaseRecord, UUID(value))
        except ValueError:
            continue
        if kb is None or kb.tenant_id != agent.tenant_id or kb.visibility == "tenant":
            continue
        if kb.visibility == "scoped" and not broad and covered_by(
                session, agent.tenant_id, audience,
                session.scalars(select(KnowledgeBaseAudienceRecord).where(
                    KnowledgeBaseAudienceRecord.kb_id == kb.id)).all()):
            continue
        raise InvalidConfiguration(f"binding_scope_narrower:{kb.name}")


def agents_exposing_base(session: Session, kb: KnowledgeBaseRecord) -> list[str]:
    """Names of live agents of the base's space that bind it and that members besides their creator may use."""
    names = []
    for agent in session.scalars(select(AgentRecord).where(
            AgentRecord.tenant_id == kb.tenant_id, AgentRecord.status != ARCHIVED)):
        if str(kb.id) in _bound_base_ids(session, agent) and agent_has_other_users(session, agent):
            names.append(agent.name)
    return sorted(names)


def convert_agent_to_enterprise(session: Session, principal: Principal, tenant_id: UUID, agent_id: UUID) -> AgentRecord:
    """Turn a member's personal agent into an enterprise agent (owner or admin only)."""
    with session.begin():
        user = resolve_user(session, principal)
        require_tenant(session, tenant_id)
        membership = require_membership(session, tenant_id, user.id)
        if membership.role not in FULL_ROLES:
            raise Forbidden("Only an enterprise owner or admin can convert a personal agent")
        agent = session.scalar(select(AgentRecord).where(
            AgentRecord.id == agent_id, AgentRecord.tenant_id == tenant_id).with_for_update())
        if agent is None or agent.status == ARCHIVED:
            raise NotFound("Agent not found")
        if agent.ownership == ENTERPRISE:
            raise Conflict("The agent is already an enterprise agent")
        bound = [binding_snapshot(row) for row in session.scalars(
            select(ResourceBindingRecord).where(ResourceBindingRecord.agent_id == agent.id))]
        agent.ownership = ENTERPRISE
        try:
            check_knowledge_ownership(session, agent, bound)
        except InvalidConfiguration as exc:
            raise Conflict(f"Convert the bound personal knowledge base first ({exc})") from None
        try:
            check_binding_scope(session, agent)
        except InvalidConfiguration as exc:
            raise Conflict(f"Make the bound knowledge base visible to the enterprise first ({exc})") from None
        agent.updated_at = utc_now()
        audit(session, tenant_id, user.id, "agent.converted_to_enterprise", "agent", str(agent.id),
              {"creator_id": str(agent.created_by)})
    return agent


def check_knowledge_dependencies(bindings: list[ResourceBindingRecord]) -> None:
    """An agent that binds knowledge bases must bind ``search_knowledge``."""
    if any(binding.kind == "knowledge_base" for binding in bindings) and not any(
            binding.kind == "tool" and binding.resource_id == "search_knowledge" for binding in bindings):
        raise InvalidConfiguration("knowledge_dependency_missing:search_knowledge")


def binding_snapshot(binding: ResourceBindingRecord) -> dict[str, Any]:
    return {
        "kind": binding.kind,
        "resource_id": binding.resource_id,
        "resource_version_id": binding.resource_version_id or None,
        "source_tenant_id": str(binding.source_tenant_id),
        "config": binding.binding_config,
    }

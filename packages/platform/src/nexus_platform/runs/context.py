"""Durable execution context; model execution stays in runtimes."""
from __future__ import annotations
from dataclasses import dataclass
from uuid import UUID
from nexus_core.platform import CredentialRef, Principal
from nexus_core.runtime import ModelMessage, RuntimeProgress
from nexus_core.runtime.context import ContextBlock, RunContextSnapshot


@dataclass(frozen=True)
class ExecutionContext:
    run_id: UUID
    session_id: UUID
    tenant_id: UUID
    principal_id: UUID
    principal: Principal
    runtime_type: str
    provider: str
    model_name: str
    options: dict
    credential: CredentialRef | None
    messages: tuple[ModelMessage, ...]
    bindings: tuple[tuple[str, str, str], ...]
    budgets: dict
    progress: RuntimeProgress
    history_run_ids: tuple[UUID, ...]
    #: MCP service ids bound to the agent (from the frozen config snapshot). Resolved live at execution.
    mcp_service_ids: tuple[str, ...] = ()

    #: Authorized, named contributions; worker renders these with the pure request assembler.
    context_blocks: tuple[ContextBlock, ...] = ()
    source_watermark: int = 0
    #: Summary version observed while preparing the source history; used for optimistic publication.
    handoff_id: str | None = None
    model_profile_id: str = ''
    #: Diagnostics only. Never added to model messages or an authorization decision.
    preparation_ms: float | None = None
    preparation_hits: tuple[str, ...] = ()
    #: Main-request policy set by the interactive submission entry point.
    public_progress: bool = False
    #: Owning agent id for this Run (used for authorization and private skills).
    agent_id: UUID | None = None
    #: Stable persisted workspace directory names: (tenant_dir, user_dir, session_dir).
    workspace_dirs: tuple[str, str, str] | None = None
    #: Automation run metadata frozen in ``config_snapshot["automation"]`` (if triggered by a schedule/event).
    automation: dict | None = None
    #: 最终授权装配结果，仅在当前 Run 内传递。
    snapshot: RunContextSnapshot | None = None
    codex_policy_digest: str = ""
    file_refs: tuple[dict, ...] = ()
    preparation_metrics: tuple[tuple[str, float], ...] = ()

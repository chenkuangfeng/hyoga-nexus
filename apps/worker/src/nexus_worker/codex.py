"""Worker composition root for the external Codex ``app-server`` runtime (roadmap step 4)."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import tempfile
from collections.abc import Iterable, Iterator
from dataclasses import fields, replace
from pathlib import Path
from typing import Any
from uuid import UUID

from nexus_core.native import NativePolicy
from nexus_core.runtime.context import context_digest
from nexus_platform.agents.codex import resolve_codex_settings
from nexus_platform.skills.codex import authoring_tools
from .codex_skills import CodexSkillHandler
from .toolbox import Toolbox, toolbox_definition
from nexus_core.platform import utc_now
from nexus_core.runtime import (
    CancellationTokenPort,
    ExecutionBudget,
    RunContext,
    RunRequest,
    RuntimeFault,
    RuntimeOutcome,
    ToolCall,
    ToolDefinition,
)
from nexus_platform.configuration import CodexSettings, DatabaseConfigurationError, codex_settings
from nexus_platform.errors import PlatformError
from nexus_platform.mcp.common import RUN_OPERATIONS, RUN_WRITES
from nexus_platform.models.provider_settings import StoredCredentialResolver
from nexus_platform.persistence.models import RunRecord, SkillVersionRecord
from nexus_platform.runs.dbexec import run_db
from nexus_platform.sessions.codex_bindings import get_codex_binding, user_codex_home
from nexus_runtimes.adapters.codex import (
    NEXUS_PLATFORM_MCP_SERVER,
    CodexRuntimeAdapter,
    CodexSessionBindingState,
    codex_sandbox_read_paths,
    probe_codex_cli_sync,
)
from nexus_runtimes.adapters.codex.prompt import custom_base_instructions
from nexus_sandbox import leases
from nexus_sandbox.files import HostFileStore
from nexus_tools.guard import scan as scan_guard_rules

from nexus_runtimes.adapters.codex.approvals import is_token_cancelled
from .artifacts import register_outputs
from .sandbox_runtime import workspace_root


class _WorkspaceOutputHolder:
    """Minimal ``output_files()`` adapter around ``HostFileStore`` for ``register_outputs``."""

    def __init__(self, store: HostFileStore, workspace_dir: Path, outputs_dir: Path) -> None:
        self._store = store
        self.workspace_dir = workspace_dir
        self.outputs_dir = outputs_dir

    def output_files(self):
        return self._store.output_files()

    def cleanup_empty(self) -> None:
        for folder in (self.outputs_dir, self.outputs_dir.parent, self.outputs_dir.parent.parent):
            with contextlib.suppress(OSError):
                if folder.is_dir() and not folder.is_symlink() and not any(folder.iterdir()):
                    folder.rmdir()


def _prepare_session_workspace(context) -> _WorkspaceOutputHolder:
    root = workspace_root().resolve()
    dirs = context.workspace_dirs
    t_dir = dirs[0] if dirs and dirs[0] else str(context.tenant_id)
    u_dir = dirs[1] if dirs and dirs[1] else str(context.principal_id)
    s_dir = dirs[2] if dirs and dirs[2] else str(context.session_id)
    from nexus_core.workspace import WorkspaceLayout
    from nexus_core.native import NativePolicy
    from nexus_sandbox.settings import load_config
    layout = WorkspaceLayout(root, t_dir, u_dir)
    from nexus_sandbox.paths import check_user_layout
    check_user_layout(layout.owner)
    base = layout.session(s_dir)
    profile = NativePolicy(**context.budgets.get("behavior", {})).sandbox_profile
    settings = load_config().get(profile)
    workspace_dir = layout.workspace
    outputs_dir = base / "outputs"
    if workspace_dir.resolve() != workspace_dir or outputs_dir.resolve() != outputs_dir:
        raise RuntimeFault("runtime_unavailable")
    workspace_dir.mkdir(parents=True, exist_ok=True)
    outputs_dir.mkdir(parents=True, exist_ok=True)
    file_store = HostFileStore(
        workspace_dir,
        outputs_dir,
        quota_bytes=(settings.workspace_quota_mb if settings else 512) * 1024 * 1024,
        mutation_lock=(root, leases.session_name(str(context.tenant_id), f"user-{u_dir}")),
    )
    return _WorkspaceOutputHolder(file_store, workspace_dir, outputs_dir)


class _DbCodexSessionBinding:
    """Database-backed ``CodexSessionBindingPort``. Threads live in the shared user-level home."""

    def __init__(self, factory, store, *, tenant_id: UUID, session_id: UUID) -> None:
        self._factory = factory
        self._store = store
        self._revision = None
        self._tenant_id = tenant_id
        self._session_id = session_id

    async def load(self) -> CodexSessionBindingState:
        """恢复线程或分支历史之前，重新核验租约、历史和插件来源。"""
        await self._store.authorize_context()

        def _read() -> tuple[str | None, str | None]:
            with self._factory() as db:
                row = get_codex_binding(db, self._session_id)
                if row is None:
                    return None, None
                self._revision = (row.id, row.updated_at, row.external_session_id)
                caps = row.recovery_capabilities if isinstance(row.recovery_capabilities, dict) else {}
                from nexus_platform.runs.codex_sync import reusable
                if not reusable(db, self._store.context, caps):
                    return None, None
                pending_fork = caps.get("pending_fork_from_thread_id")
                return row.external_session_id or None, str(pending_fork) if pending_fork else None

        ext_id, pending_fork = await run_db(_read)
        return CodexSessionBindingState(external_thread_id=ext_id, pending_fork_from_thread_id=pending_fork)

    async def save(self, thread_id: str, *, forked_from: str | None = None) -> None:
        await self._store.commit_codex_binding(self._revision, thread_id, forked_from=forked_from)

    async def confirm(self) -> None:
        """重用已有线程前再次验证租约与绑定版本。"""
        await self._store.commit_codex_binding(self._revision, None)


class _StoreCodexApprovalBridge:
    """In-flight approval and command-guard bridge backed by ``DurableRuntimeStore``."""

    def __init__(self, store, *, tool_access: str, deny_escalation=False) -> None:
        self.deny_escalation = deny_escalation
        self._store = store
        self._tool_access = tool_access

    @property
    def tool_access(self) -> str:
        return self._tool_access

    def scan_command(self, command: str) -> tuple[str | None, list[dict[str, Any]]]:
        if not command.strip():
            return None, []
        findings = scan_guard_rules("bash", {"command": command})
        if not findings:
            return None, []
        rules = [
            {
                "rule_id": f.rule_id,
                "severity": f.severity,
                "param": f.param,
                "description": f.description,
                "remediation": f.remediation,
            }
            for f in findings
        ]
        return findings[0].severity, rules

    async def record_guard_finding(
        self, call: ToolCall, rules: list[dict[str, Any]], *, blocked: bool
    ) -> None:
        await self._store.emit(
            "tool.guard_finding",
            {
                "tool_name": call.name,
                "tool_call_id": call.id,
                "blocked": blocked,
                "findings": rules[:5],
            },
        )

    async def check_grant(self, call: ToolCall) -> bool:
        return not self.deny_escalation and bool(await self._store.grant(call))

    async def await_decision(
        self,
        call: ToolCall,
        *,
        reason: str,
        risk: str,
        rules: list[dict[str, Any]],
        token: CancellationTokenPort,
    ) -> str:
        if self.deny_escalation and call.name in ("exec_command", "apply_patch"):
            return "rejected"
        approval_id = await self._store.begin_inline_approval(
            call, reason=reason, risk=risk, rules=rules
        )
        while True:
            if is_token_cancelled(token):
                with contextlib.suppress(Exception):
                    await self._store.poll_inline_approval(approval_id)
                return "cancelled"
            settled = await self._store.poll_inline_approval(approval_id)
            if settled is not None:
                return settled
            await self._store.wait_for_signal_async(0.5)


def _parse_execution_budget(budgets_dict: dict[str, Any]) -> ExecutionBudget:
    names = {field.name for field in fields(ExecutionBudget)}
    options = {key: value for key, value in budgets_dict.items() if key in names}
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in options.values()):
        raise RuntimeFault("runtime_budget_invalid")
    if any(
        not isinstance(options.get(key, 1), int)
        for key in ("max_rounds", "max_tokens", "max_output_tokens", "max_errors", "max_context_tokens")
    ):
        raise RuntimeFault("runtime_budget_invalid")
    try:
        return ExecutionBudget(**options)
    except ValueError:
        raise RuntimeFault("runtime_budget_invalid") from None


def _toml_quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def workspace_permissions(workspace: Path, outputs: Path, home: Path, *, read_only: bool,
                          network: bool, automated: bool = False,
                          cli_paths: Iterable[str] = ()) -> list[str]:
    """仅向模型命令开放本轮授权路径。CLI 控制进程单独维护运行状态。

    命名权限档位会收窄沙箱挂载根，CLI 在沙箱内重建命令进程时仍需读取自身安装位置；
    ``cli_paths`` 只放行实际存在的可执行文件路径，不放行其所在用户目录。
    """
    from nexus_core.workspace import MANAGED_DIRECTORIES
    access = "read" if read_only else "write"
    paths = {":minimal": "read", str(workspace): "deny" if automated else access,
             str(home / "skills"): "read"}
    for child in MANAGED_DIRECTORIES:
        paths[str(workspace / child)] = "deny"
    paths[str(outputs)] = access
    for path in cli_paths:
        paths[path] = "read"
    # 项目指令可读取，但不能由 Shell 直接改写后使下一轮自动信任。
    if not automated:
        for name in ("AGENTS.md", "AGENTS.override.md"):
            paths[str(workspace / name)] = "read"
    rules = ",".join(f"{_toml_quote(path)}={_toml_quote(mode)}" for path, mode in paths.items())
    enabled = "true" if network and not read_only else "false"
    return ["-c", 'default_permissions="nexus"',
            "-c", f"permissions.nexus={{filesystem={{{rules}}},network={{enabled={enabled}}}}}"]


def sandbox_args(read_only: bool, network_access: bool, outputs_dir: Path) -> list[str]:
    """生成启动时的沙箱覆盖项，自检与实际 Worker 使用相同的路径转义。"""
    if read_only:
        return ["-c", 'sandbox_mode="read-only"', "-c", 'approval_policy="never"']
    return [
        "-c", 'sandbox_mode="workspace-write"',
        "-c", 'approval_policy="on-request"',
        "-c", f"sandbox_workspace_write.network_access={'true' if network_access else 'false'}",
        "-c", f"sandbox_workspace_write.writable_roots=[{_toml_quote(str(outputs_dir))}]",
    ]


def _codex_tool_definitions(tool_access: str) -> tuple[ToolDefinition, ...]:
    """为自定义模式的轨迹快照提供本轮开放的原生工具定义；平台工具经 ``toolbox`` 声明。"""
    read_only = tool_access in ("read_only", "strict")
    strict = tool_access == "strict"
    tools: list[ToolDefinition] = [
        ToolDefinition(
            "exec_command",
            "Execute a shell command inside the authorized user workspace.",
            {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "cwd": {"type": "string"},
                },
                "required": ["command"],
            },
            read_only=read_only,
            requires_approval=strict,
        ),
    ]
    if not read_only:
        tools.append(
            ToolDefinition(
                "apply_patch",
                "Create, update or delete files inside the authorized user workspace.",
                {
                    "type": "object",
                    "properties": {
                        "changes": {"type": "array"},
                    },
                    "required": ["changes"],
                },
                read_only=False,
                requires_approval=strict,
            )
        )
    return tuple(tools)


def profile_provider_args(base_url: str, protocol: object) -> list[str]:
    """生成自定义模型的启动参数，不把 Chat Completions 地址静默当成 Responses。

    没有自定义地址时沿用 CLI 内置供应商。旧记录未声明协议时保留既有 Responses 默认值。
    """
    if not base_url:
        return []
    if protocol not in (None, "", "openai_responses"):
        raise RuntimeFault("codex_model_protocol_unsupported")
    return [
        # 部分版本在 thread/start 前已初始化默认供应商，必须在启动时就指定。
        "-c", 'model_provider="nexus_provider"',
        "-c", 'model_providers.nexus_provider.name="Hyoga Nexus Provider"',
        "-c", f"model_providers.nexus_provider.base_url={_toml_quote(base_url)}",
        "-c", 'model_providers.nexus_provider.env_key="NEXUS_CODEX_API_KEY"',
        "-c", 'model_providers.nexus_provider.wire_api="responses"',
    ]


@contextlib.contextmanager
def _login_file(source: Path | None, home: Path) -> Iterator[None]:
    """为 CLI 进程原子维护文件式登录凭据，不导入配置、插件和历史。

    文件登录常驻用户级 ``CODEX_HOME``，并发 Run 用临时文件加 rename 替换，任一 Run 结束都不删除
    其他 Run 正在使用的凭据。平台模型模式只经环境变量传密钥，不保留登录文件。
    """
    target = home / "auth.json"
    if source is None:
        if target.is_symlink() or target.is_file():
            with contextlib.suppress(OSError):
                target.unlink()
        yield
        return
    origin = source / "auth.json"
    try:
        if origin.is_symlink() or not origin.is_file():
            raise RuntimeFault("model_credential_unavailable")
        fd, temporary = tempfile.mkstemp(dir=home, prefix=".auth-", suffix=".tmp")
    except OSError:
        raise RuntimeFault("model_credential_unavailable") from None
    try:
        try:
            with os.fdopen(fd, "wb") as out, origin.open("rb") as src:
                shutil.copyfileobj(src, out)
                out.flush()
                os.fsync(out.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, target)
        except OSError:
            raise RuntimeFault("model_credential_unavailable") from None
        yield
    finally:
        with contextlib.suppress(OSError):
            Path(temporary).unlink()


def _instruction_context(context) -> tuple[str, str | None, str | None]:
    """Read the role, channel locale and readable knowledge-base names prepared for this Run."""
    role, locale, knowledge = "", None, None
    for block in context.context_blocks or ():
        if block.key == "agent:instructions":
            role = block.text
        elif block.key == "channel:locale":
            locale = block.text.removeprefix("Reply in ").split(" unless", 1)[0]
        elif block.key == "knowledge:catalog":
            knowledge = block.text
    return role, locale, knowledge


async def execute_codex_context(
    factory,
    context,
    store,
    token: CancellationTokenPort,
    *,
    resolver=None,
    codex_client_factory=None,
    codex_settings_override: CodexSettings | None = None,
) -> RuntimeOutcome:
    """Assemble and run ``CodexRuntimeAdapter`` for an already-prepared ``ExecutionContext``."""
    from .native import DeploymentCredentialResolver

    try:
        settings = codex_settings_override or codex_settings()
    except DatabaseConfigurationError:
        raise RuntimeFault("runtime_not_configured") from None

    if not settings.enabled:
        raise RuntimeFault("runtime_unavailable")

    deployment = settings
    try:
        mode, settings = resolve_codex_settings(deployment, context.budgets.get("codex"))
    except ValueError:
        raise RuntimeFault("runtime_not_configured") from None

    # 能力由部署在 [codex] 中按所装 CLI 手工声明；这里的版本只作最低协议门槛和诊断。
    steer_enabled = settings.steer
    if codex_client_factory is None:
        probe = await run_db(probe_codex_cli_sync, settings.codex_bin)
        if not probe.available or not probe.version_supported:
            raise RuntimeFault("runtime_unavailable")

    try:
        policy = NativePolicy(**context.budgets.get("behavior", {}))
    except (ValueError, TypeError):
        raise RuntimeFault("runtime_budget_invalid") from None

    budget = _parse_execution_budget(context.budgets)
    automation_meta = context.automation if isinstance(context.automation, dict) else None
    effective_tool_access = (
        "read_only"
        if automation_meta and "read_only" in (automation_meta.get("permission_level"), automation_meta.get("access_level"))
        else policy.tool_access
    )
    read_only = effective_tool_access in ("read_only", "strict")

    use_profile_cred = settings.auth_mode == "model_profile"
    if not use_profile_cred and settings.codex_home is None:
        raise RuntimeFault("model_credential_unavailable")
    bridge_protocol = context.options.get("protocol") in ("openai_chat_completions", "anthropic_messages")
    provider_args: list[str] = []
    if use_profile_cred:
        if not context.credential:
            raise RuntimeFault("model_credential_unavailable")
        if not bridge_protocol:
            provider_args = profile_provider_args(
                str(context.options.get("base_url") or "").strip(), context.options.get("protocol"),
            )

    ws_root = workspace_root().resolve()
    workspace_holder = await run_db(_prepare_session_workspace, context)
    if not context.workspace_dirs:
        raise RuntimeFault("runtime_not_configured")
    codex_home = user_codex_home(ws_root, context.workspace_dirs[0], context.workspace_dirs[1])
    codex_home.mkdir(mode=0o700, parents=True, exist_ok=True)
    from .project_rules import confirmed_rules
    workspace = workspace_holder.workspace_dir
    rules = await confirmed_rules(store, token, workspace) if mode == "original" else {}
    user_home = workspace / "home"
    user_home.mkdir(mode=0o700, exist_ok=True)
    if user_home.is_symlink():
        raise RuntimeFault("runtime_unavailable")
    for name in ("AGENTS.md", "AGENTS.override.md"):
        if (codex_home / name).exists() or (codex_home / name).is_symlink():
            raise RuntimeFault("runtime_capability_unavailable", details={"reason": "codex_global_agents"})

    extra_args = sandbox_args(read_only, settings.network_access, workspace_holder.outputs_dir)
    extra_args.extend(workspace_permissions(workspace, workspace_holder.outputs_dir, codex_home,
                                            read_only=read_only, network=settings.network_access,
                                            automated=automation_meta is not None,
                                            cli_paths=codex_sandbox_read_paths(settings.codex_bin)))
    extra_env = {"HOME": str(user_home), "USERPROFILE": str(user_home)}
    overrides = [
        # 两种提示词模式共用固定加固策略。
        *(f"features.{name}={'true' if enabled else 'false'}" for name, enabled in settings.feature_flags),
        'shell_environment_policy.exclude=["OPENAI_API_KEY","NEXUS_CODEX_API_KEY","NEXUS_MCP_BEARER_TOKEN"]',
    ]
    if mode == "custom":
        # 由平台写入简短权限说明，并屏蔽项目与嵌套 AGENTS.md。
        overrides.extend(["include_permissions_instructions=false", "include_environment_context=false",
                          "include_collaboration_mode_instructions=false", "project_doc_max_bytes=0"])
    if settings.strict_isolation:
        if codex_client_factory is not None or not settings.isolated_skills:
            raise RuntimeFault("runtime_capability_unavailable", details={"reason": "codex_skills_not_verified"})
        overrides.extend(["features.multi_agent=false", "features.goals=false", 'web_search="disabled"'])
    for override in overrides:
        extra_args.extend(["-c", override])
    secrets_to_redact: list[str] = []
    model_provider_id: str | None = None

    if use_profile_cred:
        if provider_args:
            model_provider_id = "nexus_provider"
            extra_args.extend(provider_args)
        cred_resolver = resolver or StoredCredentialResolver(factory, DeploymentCredentialResolver())
        try:
            lease = cred_resolver.resolve(
                context.credential, principal_id=context.principal_id, run_id=context.run_id
            )
        except PlatformError:
            raise RuntimeFault("model_credential_unavailable") from None
        if lease.expires_at <= utc_now():
            raise RuntimeFault("model_credential_unavailable")
        api_key = lease.reveal_for_call()
        # 自定义密钥只供该供应商读取，禁止默认端点拿到同一凭据。
        if not bridge_protocol:
            extra_env["NEXUS_CODEX_API_KEY" if provider_args else "OPENAI_API_KEY"] = api_key
            secrets_to_redact.append(api_key)

    platform_tools: list[str] = []
    writable: set[str] = set()
    handler = None
    run_skill_enabled = False
    if context.bindings:
        eligible = RUN_OPERATIONS
        if automation_meta is not None or effective_tool_access == "read_only":
            eligible = eligible - RUN_WRITES
        platform_tools = sorted(name for name, _, _ in context.bindings if name in eligible)
        if not policy.tool_groups_enabled.get("skills", True):
            platform_tools = [n for n in platform_tools
                              if n not in {"search_skills", "load_skill", "read_skill_file"}]
        from nexus_platform.runs.tool_gates import deployment_gate_facts, hidden_groups
        from nexus_tools.builtins import builtins

        def unavailable():
            with factory() as db:
                return hidden_groups(deployment_gate_facts(db, policy.sandbox_profile), policy.tool_groups_enabled)

        hidden = await run_db(unavailable)
        platform_tools = [name for name in platform_tools
                          if builtins().get(name, "v1").definition.group not in hidden]
        if (effective_tool_access != "read_only" and context.automation is None
                and policy.tool_groups_enabled.get("skills", True)):
            writable = {name for name, _, _ in context.bindings} & authoring_tools(context.tenant_id, deployment)
        writable &= {"manage_skill", "save_skill", "rollback_skill", "run_skill"}
        if effective_tool_access != "standard":
            writable.discard("run_skill")
        if "run_skill" in writable:
            from nexus_platform.skills.service import exec_skill_available

            def run_skill_available() -> bool:
                with factory() as db:
                    if not exec_skill_available(db, policy.skill_scripts, policy.sandbox_profile):
                        return False
                    run = db.get(RunRecord, context.run_id)
                    agent_id = context.agent_id
                    if agent_id is None and run and isinstance(run.config_snapshot, dict):
                        try:
                            agent_id = UUID(run.config_snapshot.get("agent_id", ""))
                        except (ValueError, TypeError):
                            agent_id = None
                    if agent_id is None:
                        return False
                    from nexus_platform.persistence.models import ResourceBindingRecord
                    from sqlalchemy import select
                    for row in db.scalars(select(ResourceBindingRecord).where(
                            ResourceBindingRecord.agent_id == agent_id,
                            ResourceBindingRecord.kind == "skill")):
                        try:
                            version = db.get(SkillVersionRecord, UUID(row.resource_version_id))
                        except ValueError:
                            continue
                        if version and version.execution == "sandbox" and version.scripts:
                            return True
                return False

            run_skill_enabled = await run_db(run_skill_available)
            if not run_skill_enabled:
                writable.discard("run_skill")
        if writable:
            from nexus_sandbox.skills import skill_workspace_for
            tenant_dir, user_dir, session_dir = context.workspace_dirs
            skill_workspace = skill_workspace_for(ws_root, tenant_dir=tenant_dir, user_dir=user_dir,
                                                  session_dir=session_dir)
            handler = CodexSkillHandler(store, writable, workspace=skill_workspace)

    native_tools = {"update_plan"}
    if not read_only:
        native_tools.update({"shell", "apply_patch"})
    base_instructions = None
    if mode == "custom":
        role, locale, knowledge = _instruction_context(context)
        base_instructions = custom_base_instructions(
            role=role,
            outputs_relative=workspace_holder.outputs_dir.relative_to(workspace).as_posix(),
            automated=automation_meta is not None,
            tool_access=effective_tool_access, network_access=settings.network_access,
            native_tools=native_tools, progress_hint=context.public_progress,
            channel_locale=locale, knowledge_catalog=knowledge,
        )
    # 线程保留模式、权限和工具声明。仅提示词变化时仍可恢复原线程并覆盖基础指令。
    skill_versions = sorted(
        (dependency.resource_id, dependency.version)
        for dependency in ((context.snapshot.manifest.dependencies if context.snapshot else ()) or ())
        if dependency.kind == "skill"
    )
    store.context = replace(store.context, codex_policy_digest=context_digest([
        mode, settings.network_access, settings.strict_isolation, overrides,
        *(["outputs_only"] if automation_meta is not None else []),
        sorted(writable), platform_tools, effective_tool_access, skill_versions, context_digest(rules),
    ]))
    try:
        generation_cfg = context.budgets.get("generation")
        effort = (
            generation_cfg.get("reasoning_effort")
            if isinstance(generation_cfg, dict)
            else context.options.get("reasoning_effort")
        )
        if effort == "off":
            effort = "none"

        max_context_tokens = int(context.budgets.get("max_context_tokens", 200000))
        codex_tools = _codex_tool_definitions(effective_tool_access) if mode == "custom" else ()
        approval = _StoreCodexApprovalBridge(store, tool_access=effective_tool_access,
                                             deny_escalation=settings.strict_isolation)

        async with contextlib.AsyncExitStack() as stack:
            bridge = None
            if platform_tools or writable or run_skill_enabled:
                toolbox = Toolbox(store, token, approval, workspace_holder.workspace_dir,
                                  platform_tools, authoring=handler,
                                  run_skill_enabled=run_skill_enabled)
                offered = await toolbox.catalog()
                if offered or toolbox.run_skill_enabled:
                    endpoint = await stack.enter_async_context(toolbox.serve())
                    offered = offered or {}
                    codex_tools += (toolbox_definition(offered, skills=toolbox.skills_available,
                                                       callable_tools=toolbox.callable_tools),)
                    if toolbox.run_skill_enabled and handler is not None:
                        codex_tools += (handler.definitions["run_skill"],)
                    extra_env["NEXUS_MCP_BEARER_TOKEN"] = toolbox.key
                    secrets_to_redact.append(toolbox.key)
                    extra_args.extend([
                        "-c", f"mcp_servers.{NEXUS_PLATFORM_MCP_SERVER}.url={_toml_quote(endpoint)}",
                        "-c", f'mcp_servers.{NEXUS_PLATFORM_MCP_SERVER}.bearer_token_env_var="NEXUS_MCP_BEARER_TOKEN"',
                    ])
            if use_profile_cred and bridge_protocol:
                from nexus_runtimes.adapters.codex.bridge import ModelBridge
                from nexus_runtimes.native.models.factory import create_model

                model = create_model(model=context.model_name, api_key=api_key,
                                     options=context.options, share_connections=True)
                bridge = ModelBridge(
                    model,
                    budget.max_output_tokens,
                    store.authorize_context,
                    store=store,
                    turn=context.progress.turns + 1,
                    model_name=context.model_name,
                    max_context_tokens=max_context_tokens,
                    base_tokens=context.progress.tokens,
                    skills_root=str(codex_home / "skills") if mode == "custom" else "",
                )
                endpoint = await stack.enter_async_context(bridge.serve())
                model_provider_id = "nexus_provider"
                extra_args.extend(profile_provider_args(endpoint, "openai_responses"))
                extra_env["NEXUS_CODEX_API_KEY"] = bridge.key
                secrets_to_redact.append(bridge.key)

            adapter_kwargs: dict[str, Any] = {
                "store": store,
                "steer_enabled": steer_enabled,
                "session_binding": _DbCodexSessionBinding(
                    factory, store, tenant_id=context.tenant_id, session_id=context.session_id
                ),
                "approval_bridge": approval,
                "workspace_cwd": str(workspace_holder.workspace_dir),
                "permission_profile": "nexus",
                "codex_bin": settings.codex_bin,
                "codex_home": str(codex_home),
                "model": context.model_name,
                "model_provider": model_provider_id,
                "reasoning_effort": str(effort) if isinstance(effort, str) else None,
                "max_context_tokens": max_context_tokens,
                "startup_timeout_seconds": settings.startup_timeout_seconds,
                "extra_args": extra_args,
                "extra_env": extra_env,
                "redact_secrets": tuple(secrets_to_redact),
                # 默认模式只记录平台提供的 MCP 声明，CLI 自带能力由其自行描述。
                "tool_definitions": codex_tools,
                "base_instructions": base_instructions,
                "strict_isolation": settings.strict_isolation,
                "mode": mode,
            }
            if bridge is not None:
                adapter_kwargs["external_trajectory_count"] = lambda: bridge.recorded_calls
            if codex_client_factory is not None:
                adapter_kwargs["client_factory"] = codex_client_factory

            adapter = CodexRuntimeAdapter(**adapter_kwargs)
            # 自定义模式已把知识库名称写入基础指令；从本轮参考中移除，避免重复注入。
            request_snapshot = context.snapshot
            if mode == "custom" and request_snapshot is not None:
                request_snapshot = replace(
                    request_snapshot,
                    blocks=tuple(block for block in request_snapshot.blocks if block.key != "knowledge:catalog"),
                )
            with _login_file(None if use_profile_cred else settings.codex_home, codex_home):
                result = await adapter.run(
                    RunRequest(run_id=str(context.run_id), messages=tuple(context.messages), budget=budget,
                               snapshot=request_snapshot),
                    RunContext(token=token, progress=context.progress),
                )
            if bridge and bridge.failure and result.status in ("failed", "completed"):
                return RuntimeOutcome("failed", bridge.failure)
            return result
    finally:
        await run_db(register_outputs, factory, context, workspace_holder)
        with contextlib.suppress(Exception):
            workspace_holder.cleanup_empty()

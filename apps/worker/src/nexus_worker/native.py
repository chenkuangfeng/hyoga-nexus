"""Application composition root for Native execution."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from contextlib import AsyncExitStack, suppress
from datetime import timedelta
from dataclasses import fields, replace

from nexus_context import extend_snapshot
from nexus_core.runtime import ContextBlock

from nexus_core.platform import utc_now

logger = logging.getLogger("nexus_worker")
from nexus_core.native import NativePolicy
from nexus_tools.builtins.services import RunServices
from nexus_core.runtime import ExecutionBudget, RunContext, RunRequest, RuntimeFault, RuntimeOutcome, ToolDefinition, ToolDisposition, ToolResult
from nexus_platform.configuration import DatabaseConfigurationError, model_credentials
from nexus_platform.models.ports import CredentialLease
from nexus_platform.models.provider_settings import StoredCredentialResolver
from nexus_platform.errors import PlatformError
from nexus_runtimes.native.models.network import provider_client
from nexus_runtimes.native.models.factory import create_model
from nexus_platform.runs.dbexec import run_db
from .artifacts import register_outputs
from nexus_platform.runs.execution import DurableRuntimeStore, prepare_execution
from nexus_platform.runs.tool_gates import deployment_gate_facts, hidden_groups
from .sandbox_runtime import session_for, skill_workspace_for, workspace_root
from .subagent import SubagentRunner
import nexus_platform.persistence.models.schedule  # noqa: F401  (registers cron_jobs with the metadata)
from nexus_runtimes.native.engine import CancellationToken, RunOrchestrator
from nexus_runtimes.native.models.openai_compatible import OpenAICompatibleModel
from nexus_tools.public import PublicGateway
from nexus_tools.gateway import OutputSpill
from nexus_tools.builtins import builtins


class DeploymentCredentialResolver:
    """Only names listed in ``[model_credentials]`` in configs/nexus.toml may be resolved.

    Stored references keep the ``environment`` backend and ``env://NAME`` handle for compatibility;
    the value now comes from the deployment file, and the table itself is the allowlist.
    """
    def resolve(self, reference, *, principal_id, run_id):
        name = reference.handle.removeprefix('env://')
        if reference.backend != 'environment' or not reference.handle.startswith('env://') or not re.fullmatch(r'[A-Z_][A-Z0-9_]*', name):
            raise RuntimeFault('model_credential_unavailable')
        try:
            value = model_credentials().get(name)
        except DatabaseConfigurationError:
            raise RuntimeFault('model_credential_unavailable') from None
        if not value:
            raise RuntimeFault('model_credential_unavailable')
        return CredentialLease(value, utc_now() + timedelta(minutes=5))


def configured_model(context, resolver):
    """Resolve this Run's short-lived credential and construct its controlled model client.

    Only explicit Chat Completions configuration is supported. Missing/expired credentials
    produce a stable RuntimeFault; platform/storage errors never expose secret diagnostics.
    """
    if context.runtime_type != 'native' or context.options.get('protocol') not in ('openai_chat_completions', 'openai_responses', 'anthropic_messages'):
        raise RuntimeFault('runtime_not_configured')
    if not context.credential:
        raise RuntimeFault('model_credential_unavailable')
    try:
        lease = resolver.resolve(context.credential, principal_id=context.principal_id, run_id=context.run_id)
    except PlatformError:
        raise RuntimeFault('model_credential_unavailable') from None
    if lease.expires_at <= utc_now():
        raise RuntimeFault('model_credential_unavailable')
    # Connections are shared per origin; the credential is resolved and sent per Run, never pooled.
    return create_model(model=context.model_name, api_key=lease.reveal_for_call(), options=context.options,
                        share_connections=True)




class ToolAccess:
    def __init__(self, store):
        self._store = store
        self.authorize, self.start, self.denied = store.authorize, store.start, store.denied
        if hasattr(store, 'authorize_many'):
            self.authorize_many = store.authorize_many
        self.finish = store.finish_tool
        self.progress = store.tool_progress
        self.approval = store.approval
        self.grant = store.grant
        self.spill = store.spill_tool_output

    async def observe(self, invocation_id: str, kind: str, payload: dict) -> None:
        """Run event about one tool call (`tool.injection_suspected`, `tool.guard_finding`)."""
        await self._store.emit(kind, {**payload, 'invocation_id': invocation_id})


#: Delay before a deferred delivery is offered again. Other sessions are not affected.
DEFER_SECONDS = 2


def admit_or_defer(factory, epoch: int, task_id, worker_id: str) -> bool:
    """Gate one ``run.execute`` delivery on its session FIFO before the Run starts.

    Returns True when the Run may start (its admission is now claimed, or it needs no gate).
    Returns False when the Run is queued behind another Run or the session is blocked: the
    Outbox lease is released and the delivery is offered again after ``DEFER_SECONDS``. The Run
    stays ``queued`` and no failure is written.
    """
    from datetime import timedelta
    from nexus_platform.persistence.models.queue import OutboxRecord
    from nexus_platform.persistence.models.run import RunRecord
    from nexus_platform.runs import session_ledger as ledger
    now = utc_now()
    with factory() as db:
        task = db.get(OutboxRecord, task_id)
        if task is None or task.message_type != 'run.execute' or task.lease_owner != worker_id:
            return True
        run = db.get(RunRecord, task.run_id)
        if run is None:
            return True
        if ledger.claim_run(db, epoch=epoch, run_id=run.id, session_id=run.session_id, now=now):
            db.commit()
            return True
        task.lease_owner, task.lease_until = None, None
        task.available_at = now + timedelta(seconds=DEFER_SECONDS)
        db.commit()
        return False


def _workspace_hint(bound, hidden, access: str) -> str:
    """仅描述本轮已绑定且未被部署隐藏的工作区能力，不授予工具访问权。"""
    from nexus_core.native import SANDBOX_TOOL_NAMES
    tools = SANDBOX_TOOL_NAMES.intersection(bound) - {"job_wait", "job_cancel"}
    if "sandbox" in hidden:
        tools = set()
    if not tools and ("run_skill" not in bound or "skills" in hidden):
        return ""
    lines = [
        "## Workspace",
        "Personal workspace root is `/workspace` (visible directly in the user's sidebar and shared across sessions and agents in this space):",
        "- `/workspace/projects` — multi-file code and project directories",
        "- `/workspace/data` — persistent task and skill data (`$NEXUS_DATA_DIR`, freely writable with custom subdirectories)",
        "- `/workspace/uploads` — user-uploaded reference files",
        "- Standalone files and custom folders may also live directly under `/workspace`.",
        "Write final deliverables intended for user download in this turn to `/outputs`.",
    ]
    if tools and "manage_skill" in bound and "skills" not in hidden:
        lines.append("Skill drafts live under `/drafts/<name>/`; published skills are managed by the platform.")
    if access == "read_only":
        mode_note = "Access mode: `read_only` (do not modify files)."
    elif access == "strict":
        mode_note = "Access mode: `strict` (file modifications require approval)."
    elif not tools.intersection({"write_file", "edit_file", "bash", "job_start"}):
        mode_note = "No direct file-writing tools are enabled in this turn."
    else:
        mode_note = "Access mode: `standard` (destructive actions require approval)."
    lines.append(f"{mode_note} Use only the tools provided in this turn.")
    return "\n".join(lines) + "\n\n"


async def execute_native(factory, task_id, worker_id, *, model_factory=None, registry_factory=None,
                         resolver=None, hooks=(), stopped=None, ledger_epoch=None, compaction_model_factory=None,
                         watchdog=None, context_providers=(), cooldowns=None,
                         codex_client_factory=None, codex_settings_override=None):
    # Trusted registration happens before preparation so restored history can validate generations.
    if context_providers:
        from nexus_platform.runs.context_plugins import register_plugin_generation
        for registration in context_providers:
            register_plugin_generation(registration.name, registration.generation)
    # Synchronous database work runs on the database pool so the Runs sharing this event loop are not stalled.
    if ledger_epoch is not None and not await run_db(admit_or_defer, factory, ledger_epoch, task_id, worker_id):
        return
    from nexus_platform.runs.preparation import ContextPreparationService
    context = await ContextPreparationService(factory).prepare_async(task_id, worker_id)
    if context is None:
        return
    store = DurableRuntimeStore(factory, context, worker_id, task_id)
    token = CancellationToken()
    monitor_error = None
    monitor_reason = None
    # Watchdog state lives for this Run only; a worker restart forgets it, so an open stall may be re-reported once.
    watch_alerted: set[str] = set()
    await run_db(store.stream_start)
    async def monitor():
        nonlocal monitor_error, monitor_reason
        next_watch = 0.0
        next_check = 0.0
        while True:
            try:
                # The database lease and cancel check runs every `lease_check_seconds`; a cancel signal on the
                # run-event channel brings it forward, so cancelling is quick without a check every 0.2 s.
                due = time.monotonic() >= next_check
                if stopped and stopped.is_set():
                    monitor_error, monitor_reason = 'interrupted', 'worker_shutdown'
                    token.cancel()
                    return
                if due and await run_db(store.heartbeat):
                    token.cancel()  # Cancellation request or revoked access; distinct from worker shutdown.
                    return
                if due:
                    next_check = time.monotonic() + store.lease_check_seconds
            except RuntimeFault as exc:
                monitor_error = 'interrupted'
                monitor_reason = exc.details.get('reason', 'worker_monitor_failed')
                token.cancel()
                return
            except Exception as exc:
                logger.error('Run heartbeat monitoring failed: run_id=%s exception_type=%s',
                             context.run_id, type(exc).__name__)
                monitor_error, monitor_reason = 'interrupted', 'worker_monitor_failed'
                token.cancel()
                return
            if watchdog is not None and time.monotonic() >= next_watch:
                next_watch = time.monotonic() + watchdog.interval_seconds
                try:
                    await run_db(store.watch, watchdog, watch_alerted)
                except Exception:
                    # Observation failures must never stop or fail the Run it observes.
                    logger.warning("Run watchdog check failed", extra={"task_id": str(task_id)}, exc_info=True)
            if await store.wait_for_signal_async(0.2):
                next_check = 0.0
    monitor_task = asyncio.create_task(monitor())
    model = None
    sandbox = None
    admission = AsyncExitStack()
    try:
        # 外层租约覆盖 CLI、后台作业和审批等待，内层文件锁仍供远端同步与脚本复用。
        # 不持有命令锁等待 MCP 回调，避免同一 Run 的平台脚本反向等待自己。
        if context.workspace_dirs and (context.runtime_type == "codex" or any(
            name in {"bash", "job_start", "write_file", "edit_file", "manage_skill", "save_skill", "run_skill"}
            for name, _, _ in context.bindings
        )):
            from nexus_sandbox import leases
            key = leases.session_name(str(context.tenant_id), "workspace-run-" + context.workspace_dirs[1])
            await admission.enter_async_context(leases.hold(workspace_root().resolve(), key, check=token.check))
        provider_registry = None
        if context_providers:
            from nexus_context.providers import ContextProviderRegistry
            from nexus_platform.runs.context_plugins import plugin_dependencies_allowed
            provider_registry = ContextProviderRegistry(generation_check=plugin_dependencies_allowed)
            for registration in context_providers:
                provider_registry.register(registration)
            cached = await store.load_context_blocks()
            blocks = await provider_registry.collect(await store.context_build_input(context.progress.turns),
                store.emit, lifetimes=('session', 'run'), cached=cached)
            if context.snapshot is None:
                raise RuntimeFault("context_configuration_invalid")
            snapshot = extend_snapshot(context.snapshot, blocks)
            context = replace(context, messages=snapshot.messages, context_blocks=snapshot.blocks, snapshot=snapshot)
            store.context = context
            if blocks:
                await store.save_context_blocks(blocks)
        reader = None
        if getattr(context, "file_refs", ()):
            from nexus_core.workspace import WorkspaceLayout
            from .file_references import ReferenceReader
            root = WorkspaceLayout(workspace_root().resolve(), *context.workspace_dirs[:2]).workspace
            reader = ReferenceReader(factory, context, root)
            try:
                await run_db(reader.check)
            except Exception as exc:
                raise RuntimeFault("workspace_reference_unavailable") from exc
        if context.runtime_type == "native" and context.workspace_dirs:
            from nexus_core.workspace import WorkspaceLayout
            root = WorkspaceLayout(workspace_root().resolve(), *context.workspace_dirs[:2]).workspace
            from nexus_sandbox.paths import check_user_layout
            check_user_layout(root.parent)
        if context.runtime_type == 'codex':
            from .codex import execute_codex_context
            outcome = await execute_codex_context(
                factory,
                context,
                store,
                token,
                resolver=resolver,
                codex_client_factory=codex_client_factory,
                codex_settings_override=codex_settings_override,
            )
        else:
            if model_factory:
                model = model_factory(context)
            else:
                from .models import configured_routing
                model = configured_routing(
                    context, factory, resolver or StoredCredentialResolver(factory, DeploymentCredentialResolver()),
                    cooldowns=cooldowns,
                )
            if context.runtime_type != 'native':
                raise RuntimeFault('runtime_not_configured')
            # Builtin definitions are shared for the process; the Run's store reaches handlers via services.
            registry = registry_factory(store) if registry_factory else builtins().fork()
            try:
                policy = NativePolicy(**context.budgets.get('behavior', {}))
            except (ValueError, TypeError):
                raise RuntimeFault('runtime_budget_invalid') from None
            from nexus_core.native.tool_context import tool_context_budget
            output_budget = tool_context_budget(context.budgets.get("max_context_tokens", 200000))
            spill = OutputSpill(output_budget.inline, output_budget.preview, output_budget.page)
            def read_gate_facts():
                with factory() as db:
                    return deployment_gate_facts(db, policy.sandbox_profile)
            hidden = hidden_groups(await run_db(read_gate_facts), policy.tool_groups_enabled)
            # The session serves the sandbox tools and `run_skill`, which is offered (see preparation) only when the
            # agent's profile is usable even if the whole sandbox group is switched off.
            needs_sandbox = 'sandbox' not in hidden or any(name == 'run_skill' for name, _, _ in context.bindings)
            dirs = context.workspace_dirs
            skill_workspace = skill_workspace_for(
                str(context.tenant_id),
                user_id=str(context.principal_id),
                tenant_dir=dirs[0] if dirs else None,
                user_dir=dirs[1] if dirs else None,
                session_dir=dirs[2] if dirs else str(context.session_id),
            )
            sandbox = None if not needs_sandbox else session_for(
                str(context.tenant_id), str(context.session_id), default_timeout=policy.sandbox_exec_timeout_seconds,
                output_limit=policy.sandbox_output_limit, profile=policy.sandbox_profile,
                user_id=str(context.principal_id),
                agent_id=str(context.agent_id) if context.agent_id is not None else None,
                tenant_dir=dirs[0] if dirs else None,
                user_dir=dirs[1] if dirs else None,
                session_dir=dirs[2] if dirs else None, execution_id=str(context.run_id))
            services = RunServices(store, context.progress.state, sandbox, skill_workspace=skill_workspace)
            if reader:
                if not sandbox or "sandbox" in hidden or not any(name == "read_file" for name, _, _ in context.bindings):
                    raise RuntimeFault("workspace_reference_unavailable")
                services.reference_reader = reader
            tool_access = ToolAccess(store)
            # 旧智能体仍可能保存工作笔记绑定，不再向执行网关提供该操作。
            bound = {name: version for name, version, _ in context.bindings if name != 'save_checkpoint'}
            from nexus_platform.schedule.service import is_scheduled_session
            automation_meta = context.automation or None
            is_auto = automation_meta is not None or await run_db(is_scheduled_session, factory, context.session_id)
            effective_tool_access = policy.tool_access
            if is_auto:
                # Option A autonomous execution: never ask user or create nested schedules.
                # ``auto_write`` auto-grants policy-asked non-destructive write calls while keeping guards & destructive blocked.
                from .schedule import AutomationToolAccess, StopCurrentBridge
                access_level = (automation_meta or {}).get('access_level')
                has_stop = bool(automation_meta and automation_meta.get('stop_condition') and automation_meta.get('job_id'))
                tool_access = AutomationToolAccess(
                    tool_access, auto_write=(access_level == 'auto_write'), allow_stop_current=has_stop
                )
                if access_level == 'read_only':
                    effective_tool_access = 'read_only'
                bound = {name: version for name, version in bound.items() if name not in ('ask_user', 'schedule_manage')}
                if has_stop:
                    from nexus_tools.builtins.schedule import schedule_stop_current_tool
                    stop_tool = schedule_stop_current_tool()
                    registry.register(stop_tool)
                    bound[stop_tool.definition.name] = stop_tool.definition.version
                    services.schedule_stop = StopCurrentBridge(
                        factory, context.principal, context.tenant_id, str(automation_meta['job_id'])
                    )
            elif 'schedule' not in hidden:
                from .schedule import ScheduleBridge
                services.schedule = ScheduleBridge(factory, context.principal, context.tenant_id, context.session_id)
            state = context.progress.state
            gateway = PublicGateway(
                registry, tool_access, bound, run_id=str(context.run_id),
                session_id=str(context.session_id), tenant_id=str(context.tenant_id),
                services=services, spill=spill,
                defer_output_projection=True, turn_budget=output_budget.turn, injection_scan=policy.tool_injection_scan,
                tool_access=effective_tool_access,
                hidden_groups=hidden, defer_min_tokens=policy.tool_search_min_tokens,
            )
            if state.get('standalone_greeting'):
                bound.clear()
            elif context.mcp_service_ids:
                # MCP tools bound to the agent (openspec 2026-11-08-mcp, 1.6): projected from live service/tool/policy
                # state and registered so they flow through the same authorized gateway as builtins. Every call rechecks.
                from .mcp_tools import register_mcp_tools
                await register_mcp_tools(run_db, factory, registry, bound,
                                         tenant_id=context.tenant_id, principal_id=context.principal_id,
                                         service_ids=context.mcp_service_ids, store=store)
            if dirs and context.snapshot and (hint := _workspace_hint(bound, hidden, effective_tool_access)):
                block = ContextBlock("workspace.paths", "workspace", "system", "system_catalog", 10, hint,
                                     trust="instructions")
                snapshot = extend_snapshot(context.snapshot, (block,))
                context = replace(context, messages=snapshot.messages, context_blocks=snapshot.blocks, snapshot=snapshot)
                store.context = context
            names = {field.name for field in fields(ExecutionBudget)}
            options = {key: value for key, value in context.budgets.items() if key in names}
            if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in options.values()):
                raise RuntimeFault('runtime_budget_invalid')
            if any(not isinstance(options.get(key, 1), int) for key in
                   ('max_rounds', 'max_tokens', 'max_output_tokens', 'max_errors', 'max_context_tokens')):
                raise RuntimeFault('runtime_budget_invalid')
            try:
                budget = ExecutionBudget(**options)
            except ValueError:
                raise RuntimeFault('runtime_budget_invalid') from None
            if 'media' not in hidden and policy.vision_model_profile_id:
                from .vision import VisionAnalyzer
                services.vision = VisionAnalyzer(factory, context.tenant_id, context.principal_id, policy.vision_model_profile_id)
            if 'collab' not in hidden:
                # Delegated tasks (openspec 2026-11-07-tool-expansion 8.1): a nested run with a subset of these tools.
                from .models import configured_routing
                services.delegate = SubagentRunner(
                    build_model=(lambda: model_factory(context)) if model_factory else
                    (lambda: configured_routing(
                        context, factory, resolver or StoredCredentialResolver(factory, DeploymentCredentialResolver()),
                        cooldowns=cooldowns,
                    )),
                    registry=registry, parent_bindings=bound, parent_policy=policy, hidden_groups=hidden, access=tool_access,
                    services_store=store, sandbox=sandbox, skill_workspace=skill_workspace, token=token,
                    parent_progress=context.progress, parent_budget=budget,
                    emit=store.emit, run_id=str(context.run_id), session_id=str(context.session_id), tenant_id=str(context.tenant_id))
            if compaction_model_factory is None and policy.compaction_model_profile_id:
                # The summarizer is authorized per summary call; a revoked grant degrades compaction only.
                from .models import compaction_model
                profile_id = policy.compaction_model_profile_id
                compaction_resolver = resolver or StoredCredentialResolver(factory, DeploymentCredentialResolver())
                compaction_model_factory = lambda: compaction_model(
                    context, factory, compaction_resolver, profile_id, cooldowns=cooldowns,
                )
            runtime = RunOrchestrator(model, gateway, store, hooks=hooks, policy=policy,
                                      compaction_model_factory=compaction_model_factory, context_providers=provider_registry,
                                      public_progress=context.public_progress)
            outcome = await runtime.run(
                RunRequest(run_id=str(context.run_id), messages=tuple(context.messages), budget=budget,
                           snapshot=context.snapshot),
                RunContext(token=token, progress=context.progress))
    except RuntimeFault as exc:
        outcome = RuntimeOutcome('interrupted' if exc.code == 'interrupted' else 'failed', exc.code, error_details=exc.details)
    except Exception as exc:
        # Log exception type and code locations, never provider bodies, exception text or local variables.
        import traceback
        locations = ' -> '.join(f'{frame.filename}:{frame.lineno} ({frame.name})'
                                for frame in traceback.extract_tb(exc.__traceback__)[-8:])
        logger.error('Native Run failed: run_id=%s exception_type=%s locations=%s',
                     context.run_id, type(exc).__name__, locations)
        outcome = RuntimeOutcome('failed', 'runtime_error')
    finally:
        try:
            if sandbox is not None:
                # Background commands belong to the Run that started them (openspec 2026-11-07-tool-expansion 4.7).
                with suppress(Exception):
                    await sandbox.close_jobs()
                with suppress(Exception):
                    await asyncio.to_thread(sandbox.cleanup_view)
                # Files under /outputs become downloadable artifacts, also when the Run failed or was cancelled.
                await run_db(register_outputs, factory, context, sandbox)
                # Prune empty per-session folders so sessions without files never leave empty directories behind.
                with suppress(Exception):
                    sandbox.cleanup_empty()
        finally:
            await admission.aclose()
        monitor_task.cancel()
        with suppress(asyncio.CancelledError):
            await monitor_task
        if model:
            with suppress(Exception):
                await model.close()
    if monitor_error:
        outcome = RuntimeOutcome('interrupted', monitor_error, error_details={'reason': monitor_reason})
    await run_db(store.finish, outcome)
    await run_db(store.stream_finish)

"""``CodexRuntimeAdapter`` implementing ``AgentRuntime`` over ``codex app-server`` (roadmap step 4)."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from pathlib import Path
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from nexus_core.runtime import (
    AgentRuntime,
    CancellationTokenPort,
    ExecutionBudget,
    ModelMessage,
    RunContext,
    RunRequest,
    RuntimeCapabilities,
    RuntimeFault,
    RuntimeOutcome,
    RuntimeProgress,
    ToolCall,
    ToolDefinition,
)

from .approvals import CodexApprovalBridgePort, handle_codex_server_request, is_token_cancelled
from .client import (
    TRANSPORT_CLOSED_CODE,
    AppServerWireEvent,
    AsyncCodexAppServerClient,
    CodexAppServerError,
    CodexTransportClosedError,
)
from .errors import classify_codex_error
from .session import prepare_thread
from .compaction import CodexCompaction
from .usage import CodexUsageTracker
from .projector import (
    REASONING_DELTA_METHODS,
    TEXT_DELTA_METHODS,
    TOOL_ITEM_TYPES,
    TOOL_OUTPUT_DELTA_METHODS,
    delta_text,
    has_turn_aborted_marker,
    notification_belongs_to_turn,
    project_tool_completion,
    project_input,
    summarize_file_changes,
    tool_call_from_item,
)

@dataclass(frozen=True)
class CodexSessionBindingState:
    """Stored thread mapping for one Nexus Session."""

    external_thread_id: str | None = None
    pending_fork_from_thread_id: str | None = None


class CodexSessionBindingPort(Protocol):
    """Persistence port for ``runtime_session_bindings`` (implemented in ``nexus_worker``)."""

    async def load(self) -> CodexSessionBindingState: ...

    async def save(self, thread_id: str, *, forked_from: str | None = None) -> None: ...

    async def confirm(self) -> None: ...


class CodexDurableStorePort(Protocol):
    """Subset of ``DurableRuntimeStore`` methods used by ``CodexRuntimeAdapter``."""

    async def claim_codex_steer(self) -> tuple[str, str] | None: ...
    async def resolve_codex_steer(self, directive_id: str, accepted: bool) -> None: ...
    async def emit(self, kind: str, payload: dict[str, object]) -> None: ...
    async def message(self, message: ModelMessage) -> str | None: ...
    async def save_progress(self, progress: RuntimeProgress) -> None: ...
    async def start(self, call: ToolCall, binding_id: str | None) -> str: ...
    async def tool_progress(self, invocation_id: str, text: str) -> None: ...
    async def finish_tool(
        self, invocation_id: str, status: str, summary: str, error_code: str | None
    ) -> None: ...


class _ActiveClock:
    """Tracks active execution seconds while excluding human approval wait intervals."""

    def __init__(self, initial_seconds: float, limit_seconds: float) -> None:
        self._accumulated = max(0.0, float(initial_seconds))
        self._limit = float(limit_seconds)
        self._resumed_at: float | None = time.monotonic()

    def pause(self) -> None:
        if self._resumed_at is not None:
            self._accumulated += max(0.0, time.monotonic() - self._resumed_at)
            self._resumed_at = None

    def resume(self) -> None:
        if self._resumed_at is None:
            self._resumed_at = time.monotonic()

    @property
    def elapsed(self) -> float:
        if self._resumed_at is None:
            return self._accumulated
        return self._accumulated + max(0.0, time.monotonic() - self._resumed_at)

    @property
    def remaining(self) -> float:
        return self._limit - self.elapsed

    @property
    def expired(self) -> bool:
        return self.remaining <= 0.0


class _PausingApprovalBridge:
    """Wraps ``CodexApprovalBridgePort`` so active budget timing pauses during user approval waits."""

    def __init__(self, inner: CodexApprovalBridgePort, clock: _ActiveClock) -> None:
        self._inner = inner
        self._clock = clock

    @property
    def tool_access(self) -> str:
        return self._inner.tool_access

    def scan_command(self, command: str) -> tuple[str | None, list[dict[str, Any]]]:
        return self._inner.scan_command(command)

    async def record_guard_finding(
        self, call: ToolCall, rules: list[dict[str, Any]], *, blocked: bool
    ) -> None:
        await self._inner.record_guard_finding(call, rules, blocked=blocked)

    async def check_grant(self, call: ToolCall) -> bool:
        return await self._inner.check_grant(call)

    async def await_decision(
        self,
        call: ToolCall,
        *,
        reason: str,
        risk: str,
        rules: list[dict[str, Any]],
        token: CancellationTokenPort,
    ) -> str:
        self._clock.pause()
        try:
            return await self._inner.await_decision(
                call, reason=reason, risk=risk, rules=rules, token=token
            )
        finally:
            self._clock.resume()


def isolated_skill(skill, home, workspace):
    """只信任已隔离的会话根和项目根，拒绝宿主目录及外链。"""
    if skill.get("enabled") is False:
        return True
    if not home or not workspace or not skill.get("path"):
        return False
    path = Path(skill["path"])
    roots = (Path(home) / "skills", Path(home) / "user/.agents/skills", Path(workspace) / ".agents/skills")
    return (path.is_absolute() and path.is_file() and path.resolve() == path
            and any(path.is_relative_to(root) for root in roots))


class CodexRuntimeAdapter(AgentRuntime):
    """Executes one Nexus Run against ``codex app-server`` over stdio JSON-RPC 2.0."""

    def __init__(
        self,
        *,
        store: CodexDurableStorePort,
        session_binding: CodexSessionBindingPort,
        approval_bridge: CodexApprovalBridgePort,
        workspace_cwd: str,
        steer_enabled: bool = False,
        codex_bin: str = "codex",
        codex_home: str | None = None,
        model: str | None = None,
        model_provider: str | None = None,
        reasoning_effort: str | None = None,
        max_context_tokens: int = 200000,
        startup_timeout_seconds: float = 15.0,
        extra_args: list[str] | tuple[str, ...] = (),
        extra_env: dict[str, str] | None = None,
        redact_secrets: tuple[str, ...] = (),
        tool_definitions: tuple[ToolDefinition, ...] = (),
        external_trajectory_count: Callable[[], int] | None = None,
        base_instructions: str | None = None,
        strict_isolation: bool = False,
        dynamic_tools: tuple[ToolDefinition, ...] = (),
        dynamic_handler: Callable | None = None,
        client_factory: Callable[..., AsyncCodexAppServerClient] = AsyncCodexAppServerClient,
    ) -> None:
        self._store = store
        self._steer_enabled = steer_enabled
        self._session_binding = session_binding
        self._approval_bridge = approval_bridge
        self._read_only = approval_bridge.tool_access in ("read_only", "strict")
        self._workspace_cwd = workspace_cwd
        self._codex_bin = codex_bin
        self._codex_home = codex_home
        self._model = (model or "").strip() or None
        self._model_provider = (model_provider or "").strip() or None
        self._reasoning_effort = (
            reasoning_effort
            if reasoning_effort in ("none", "minimal", "low", "medium", "high", "xhigh", "max")
            else None
        )
        self._max_context_tokens = max_context_tokens
        self._startup_timeout = startup_timeout_seconds
        self._extra_args = tuple(extra_args)
        self._extra_env = dict(extra_env or {})
        self._redact_secrets = redact_secrets
        self._tool_definitions = tuple(tool_definitions)
        self._external_trajectory_count = external_trajectory_count
        self._base_instructions = base_instructions
        self._strict_isolation = strict_isolation
        self._dynamic_tools = dynamic_tools
        self._dynamic_handler = dynamic_handler
        self._client_factory = client_factory

    def capabilities(self) -> RuntimeCapabilities:
        """Report runtime port capabilities (waiting_input is False; approvals & cancellation are True)."""
        return RuntimeCapabilities(
            streaming=True,
            tools=True,
            waiting_input=False,
            cancellation=True,
            resume=True,
        )

    async def run(self, request: RunRequest, context: RunContext) -> RuntimeOutcome:
        budget = request.budget
        token = context.token
        progress = context.progress or RuntimeProgress()
        clock = _ActiveClock(progress.active_seconds, budget.max_seconds)
        bridge = _PausingApprovalBridge(self._approval_bridge, clock)

        if is_token_cancelled(token):
            return RuntimeOutcome("cancelled", "cancelled")

        client = self._client_factory(
            codex_bin=self._codex_bin,
            codex_home=self._codex_home,
            cwd=self._workspace_cwd,
            extra_args=self._extra_args,
            extra_env=self._extra_env,
            redact_secrets=self._redact_secrets,
        )

        trajectory_id: str | None = None
        prepared_request_snapshot: dict[str, Any] | None = None
        input_estimate = 1
        recorded_tool_calls: list[ToolCall] = []
        recorded_reasoning: list[str] = []
        turn_number = progress.turns + 1
        compaction = CodexCompaction(self._store, turn_number)
        attempt_limit = budget.max_model_attempts or max(4, budget.max_rounds * 2)
        thread_id: str | None = None
        turn_id: str | None = None
        latest_usage: dict[str, int] = {}
        outcome = RuntimeOutcome("failed", "runtime_error")
        final_assistant_text = ""
        phase = "initialize"

        async def record_attempt() -> None:
            if progress.model_attempts >= attempt_limit:
                details = {
                    "reason": "max_model_attempts",
                    "used": progress.model_attempts,
                    "limit": attempt_limit,
                }
                await self._store.emit(
                    "budget.exhausted",
                    {"turns": progress.turns, "tokens": progress.tokens, **details},
                )
                raise RuntimeFault("budget_exhausted", details=details)
            progress.model_attempts += 1

        try:
            projection = project_input(request.messages, request.snapshot,
                                       min(self._max_context_tokens, budget.max_context_tokens),
                                       budget.max_output_tokens, compact=self._base_instructions is not None)
            developer_instructions = projection.instructions
            binding = await self._session_binding.load()
            await client.start()
            await client.initialize(
                capabilities={"experimentalApi": True} if self._dynamic_tools else {},
                timeout=min(self._startup_timeout, max(0.001, clock.remaining)),
                token=token,
            )

            if self._strict_isolation:
                phase = "skills"
                result = await client.request("skills/list", {"cwds": [self._workspace_cwd], "forceReload": True},
                                              timeout=self._startup_timeout, token=token)
                entries = result.get("data") or []
                if (len(entries) != 1 or entries[0].get("cwd") != self._workspace_cwd
                        or entries[0].get("errors") or not isinstance(entries[0].get("skills"), list)
                        or any(not isolated_skill(skill, self._codex_home, self._workspace_cwd)
                               for skill in entries[0]["skills"])):
                    raise RuntimeFault("runtime_capability_unavailable", details={"reason": "codex_skill_isolation"})
            phase = "thread"
            async with asyncio.timeout(max(0.0, clock.remaining)):
                thread_id, resumed = await prepare_thread(
                    client, self._session_binding, binding, cwd=self._workspace_cwd,
                    developer_instructions=developer_instructions, read_only=self._read_only,
                    model=self._model, provider=self._model_provider, token=token,
                    base_instructions=self._base_instructions,
                    dynamic_tools=tuple({"type": "function", "name": t.name, "description": t.description,
                                         "inputSchema": t.parameters} for t in self._dynamic_tools),
                    timeout=self._startup_timeout,
                )
            turn_input = projection.turn(resumed)

            tracker = CodexUsageTracker(resumed=resumed)
            progress.turns = turn_number
            input_estimate = max(1, (len(developer_instructions.encode("utf-8")) + sum(len(item["text"].encode("utf-8")) for item in turn_input)) // 3)
            request_messages: list[dict[str, Any]] = []
            if self._base_instructions:
                request_messages.append({"role": "system", "content": self._base_instructions,
                                         "tool_call_id": None, "tool_calls": []})
                input_estimate += len(self._base_instructions.encode()) // 3
            if developer_instructions:
                request_messages.append({
                    "role": "developer",
                    "content": developer_instructions,
                    "tool_call_id": None,
                    "tool_calls": [],
                })
            for item in turn_input:
                request_messages.append({
                    "role": "user",
                    "content": item["text"],
                    "tool_call_id": None,
                    "tool_calls": [],
                })
            prepared_request_snapshot = {
                "runtime": "codex",
                "model": self._model or "codex-default",
                "max_context_tokens": self._max_context_tokens,
                "thread_id": thread_id,
                "resumed": resumed,
                "base_instructions_overridden": self._base_instructions is not None,
                "sandbox_mode": "read-only" if self._read_only else "workspace-write",
                "messages": request_messages,
                "tools": [
                    {
                        "name": tool.name,
                        "source": ("nexus_dynamic" if tool in self._dynamic_tools else
                                   "codex" if tool.name in {"exec_command", "apply_patch"} else "nexus_mcp"),
                        "description": tool.description,
                        "parameters": tool.parameters,
                        "side_effects": not tool.read_only,
                        "requires_approval": tool.requires_approval,
                    }
                    for tool in self._tool_definitions
                ],
            }
            if self._external_trajectory_count is None and hasattr(self._store, "start_trajectory_record"):
                trajectory_id = await self._store.start_trajectory_record(
                    turn_number,
                    progress.model_attempts + 1,
                    input_estimate,
                    prepared_request_snapshot,
                )
            await self._store.emit(
                "model.started",
                {
                    "turn": turn_number,
                    "model": self._model or "codex",
                    "context_input_tokens": None,
                    "max_context_tokens": self._max_context_tokens,
                },
            )

            turn_params: dict[str, Any] = {
                "threadId": thread_id,
                "input": turn_input,
            }
            if self._model:
                turn_params["model"] = self._model
            if self._reasoning_effort is not None:
                turn_params["effort"] = self._reasoning_effort

            # 仅提交 Turn 和确认的后续模型调用占模型预算，RPC 过载退避不占。
            await record_attempt()
            phase = "turn_start"
            turn_resp = await client.request(
                "turn/start",
                turn_params,
                timeout=min(30.0, max(0.001, clock.remaining)),
                token=token,
            )
            turn_obj = turn_resp.get("turn") if isinstance(turn_resp.get("turn"), dict) else {}
            raw_turn_id = turn_obj.get("id") or turn_resp.get("turnId")
            turn_id = str(raw_turn_id) if raw_turn_id else None

            phase = "turn"
            outcome, final_assistant_text, latest_usage = await self._drive_turn_events(
                client,
                thread_id=thread_id,
                turn_id=turn_id,
                turn_number=turn_number,
                tracker=tracker,
                compaction=compaction,
                attempt_limit=attempt_limit,
                budget=budget,
                progress=progress,
                clock=clock,
                bridge=bridge,
                token=token,
                recorded_tool_calls=recorded_tool_calls,
                recorded_reasoning=recorded_reasoning,
            )
            return outcome

        except asyncio.CancelledError:
            await self._interrupt_quietly(client, thread_id, turn_id)
            outcome = RuntimeOutcome("cancelled", "cancelled")
            return outcome
        except RuntimeFault as exc:
            await self._interrupt_quietly(client, thread_id, turn_id)
            status = "cancelled" if exc.code == "cancelled" else ("interrupted" if exc.code == "interrupted" else "failed")
            outcome = RuntimeOutcome(status, exc.code, error_details=exc.details)
            return outcome
        except CodexTransportClosedError:
            if is_token_cancelled(token):
                outcome = RuntimeOutcome("cancelled", "cancelled")
            elif client.buffer_overflowed:
                outcome = RuntimeOutcome("interrupted", "interrupted", error_details={"reason": "codex_buffer_overflow"})
            else:
                details = await client.transport_diagnostics()
                reason = "codex_process_exited" if "exit_code" in details else "codex_stream_closed"
                outcome = RuntimeOutcome("interrupted", "interrupted", error_details={
                    "reason": reason, "phase": phase, **details,
                })
                logging.getLogger(__name__).warning(
                    "Codex transport closed run_id=%s phase=%s exit_code=%s diagnostic=%s",
                    request.run_id, phase, details.get("exit_code"), details.get("diagnostic"),
                )
            return outcome
        except CodexAppServerError as exc:
            code = classify_codex_error(exc.message, client.stderr_tail(), exc.code)
            outcome = RuntimeOutcome("failed", code)
            return outcome
        except TimeoutError:
            if clock.expired:
                details = {"reason": "max_seconds", "used": clock.elapsed, "limit": budget.max_seconds}
                await self._store.emit(
                    "budget.exhausted",
                    {"turns": progress.turns, "tokens": progress.tokens, **details},
                )
                outcome = RuntimeOutcome("failed", "budget_exhausted", error_details=details)
            else:
                outcome = RuntimeOutcome("failed", "runtime_timeout")
            return outcome
        except OSError:
            outcome = RuntimeOutcome("failed", "runtime_unavailable")
            return outcome
        finally:
            with contextlib.suppress(Exception):
                await compaction.interrupt(progress.tokens)
            progress.active_seconds = clock.elapsed
            if (
                trajectory_id is None
                and self._external_trajectory_count is not None
                and self._external_trajectory_count() == 0
                and outcome.status != "completed"
                and prepared_request_snapshot is not None
                and hasattr(self._store, "start_trajectory_record")
            ):
                with contextlib.suppress(Exception):
                    trajectory_id = await self._store.start_trajectory_record(
                        turn_number,
                        max(1, progress.model_attempts),
                        input_estimate,
                        prepared_request_snapshot,
                    )
            if trajectory_id is not None and hasattr(self._store, "finish_trajectory_record"):
                latest_usage = tracker.usage
                traj_status = "completed" if outcome.status == "completed" else "failed"
                traj_err = None if traj_status == "completed" else outcome.error_code
                response_snapshot: dict[str, Any] = {
                    "runtime": "codex",
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "text": final_assistant_text,
                    "content": final_assistant_text[:4000],
                    "tool_calls": [
                        {"id": call.id, "name": call.name, "arguments": call.arguments}
                        for call in recorded_tool_calls
                    ],
                    "total_tokens": latest_usage.get("total_tokens"),
                    "context_input_tokens": tracker.last_input_tokens,
                    "usage_checkpoint": tracker.checkpoint(),
                    "buffer": client.buffer_metrics(),
                }
                if recorded_reasoning:
                    response_snapshot["reasoning"] = "\n\n".join(recorded_reasoning)[:16000]
                with contextlib.suppress(Exception):
                    await self._store.finish_trajectory_record(
                        trajectory_id,
                        status=traj_status,
                        response_snapshot=response_snapshot,
                        usage=latest_usage,
                        run_total_tokens=progress.tokens if progress.tokens > 0 else latest_usage.get("total_tokens"),
                        error_code=traj_err,
                    )
            with contextlib.suppress(Exception):
                await self._store.save_progress(progress)
            await client.close()

    async def _drive_turn_events(
        self,
        client: AsyncCodexAppServerClient,
        *,
        thread_id: str,
        turn_id: str | None,
        turn_number: int,
        tracker: CodexUsageTracker,
        compaction: CodexCompaction,
        attempt_limit: int,
        budget: ExecutionBudget,
        progress: RuntimeProgress,
        clock: _ActiveClock,
        bridge: CodexApprovalBridgePort,
        token: CancellationTokenPort,
        recorded_tool_calls: list[ToolCall] | None = None,
        recorded_reasoning: list[str] | None = None,
    ) -> tuple[RuntimeOutcome, str, dict[str, int]]:
        active_invocations: dict[str, tuple[str, ToolCall]] = {}  # item_id -> (invocation_id, call)
        pending_file_changes: dict[str, str] = {}
        interim_messages: list[str] = []
        completed_agent_messages: list[str] = []
        streamed_text_parts: list[str] = []
        reasoning_parts: list[str] = []
        latest_usage: dict[str, int] = {}
        base_tokens = progress.tokens
        step_turn = turn_number
        step_has_reasoning = False
        started = False
        interrupt_sent = False

        async def flush_interim_messages(*, keep_last: bool = False, advance_reasoning: bool = False) -> None:
            nonlocal step_turn, step_has_reasoning
            limit = 1 if keep_last else 0
            advanced = False
            while len(completed_agent_messages) > limit:
                interim_text = completed_agent_messages.pop(0)
                if interim_text.strip():
                    interim_messages.append(interim_text)
                    await self._store.message(ModelMessage("assistant", interim_text))
                    await self._store.emit(
                        "message.completed",
                        {"text": interim_text, "turn": step_turn, "interim": True},
                    )
                    step_turn += 1
                    step_has_reasoning = False
                    advanced = True
            if advance_reasoning and not advanced and step_has_reasoning:
                step_turn += 1
                step_has_reasoning = False

        async def checkpoint_usage(events: list[tuple[str, dict]]) -> None:
            """平台持久化端口将累计位置、用量事件和进度写入同一事务。"""
            progress.state["codex_usage"] = tracker.checkpoint()
            progress.active_seconds = clock.elapsed
            if hasattr(self._store, "commit"):
                await self._store.commit(events=events, progress=progress)
            else:
                for kind, payload in events:
                    await self._store.emit(kind, payload)
                await self._store.save_progress(progress)

        async def handle_notification(note: dict[str, Any]) -> RuntimeOutcome | None:
            nonlocal turn_id, latest_usage, started, step_turn, step_has_reasoning
            method = str(note.get("method") or "")
            params = note.get("params") if isinstance(note.get("params"), dict) else {}

            # thread/resume 会在 turn/started 之前回放上一轮的用量，不能作为本次消费发布。
            if not notification_belongs_to_turn(note, thread_id=thread_id, turn_id=turn_id):
                if (not started and method == "thread/tokenUsage/updated"
                        and params.get("threadId") == thread_id and params.get("turnId")):
                    tracker.seed(params)
                return None

            if method == "turn/started":
                started = True
                turn_obj = params.get("turn") if isinstance(params.get("turn"), dict) else {}
                if turn_id is None and isinstance(turn_obj.get("id"), str):
                    turn_id = turn_obj["id"]
                return None

            if method in TEXT_DELTA_METHODS:
                chunk = delta_text(params)
                if chunk:
                    if completed_agent_messages:
                        await flush_interim_messages()
                    streamed_text_parts.append(chunk)
                    await self._store.emit("message.delta", {"text": chunk, "turn": step_turn})
                return None

            if method in REASONING_DELTA_METHODS:
                chunk = delta_text(params)
                if chunk:
                    if completed_agent_messages or step_has_reasoning:
                        await flush_interim_messages(advance_reasoning=True)
                    reasoning_parts.append(chunk)
                    await self._store.emit("reasoning.delta", {"text": chunk, "turn": step_turn})
                return None

            if method in TOOL_OUTPUT_DELTA_METHODS:
                chunk = delta_text(params)
                item_id = str(params.get("itemId") or "")
                inv = active_invocations.get(item_id)
                if chunk and inv is not None:
                    await self._store.tool_progress(inv[0], chunk)
                return None

            if method == "thread/tokenUsage/updated":
                usage = tracker.update(params)
                events = []
                if tracker.incomplete and not progress.state.get("codex_usage_incomplete"):
                    progress.state["codex_usage_incomplete"] = True
                    events.append(("runtime.usage_incomplete", {"turn": turn_number}))
                if usage is not None:
                    latest_usage = usage
                    if tracker.calls > 1:
                        progress.model_attempts += 1
                    progress.tokens = base_tokens + usage["total_tokens"]
                    events.append(("usage.updated", {
                        "turn": turn_number, **usage, "run_total_tokens": progress.tokens,
                    }))
                if events:
                    await checkpoint_usage(events)
                if usage is not None:
                    if progress.model_attempts > attempt_limit:
                        details = {"reason": "max_model_attempts", "used": progress.model_attempts,
                                   "limit": attempt_limit}
                        await self._store.emit("budget.exhausted", {"turns": progress.turns,
                                                                    "tokens": progress.tokens, **details})
                        await self._interrupt_quietly(client, thread_id, turn_id)
                        return RuntimeOutcome("failed", "budget_exhausted", error_details=details)
                    if budget.max_tokens > 0 and progress.tokens > budget.max_tokens:
                        details = {"reason": "max_tokens", "used": progress.tokens, "limit": budget.max_tokens}
                        await self._store.emit(
                            "budget.exhausted",
                            {"turns": progress.turns, "tokens": progress.tokens, **details},
                        )
                        await self._interrupt_quietly(client, thread_id, turn_id)
                        return RuntimeOutcome("failed", "budget_exhausted", error_details=details)
                if tracker.incomplete and budget.max_tokens > 0:
                    await self._interrupt_quietly(client, thread_id, turn_id)
                    return RuntimeOutcome("failed", "runtime_error")
                return None

            if method in ("item/started", "item/completed"):
                item = params.get("item")
                if isinstance(item, dict) and item.get("type") == "contextCompaction":
                    if isinstance(item.get("id"), str):
                        tracker.last_input_tokens = None
                        await compaction.observe(item["id"], completed=method == "item/completed",
                                                 tokens=progress.tokens)
                    return None

            if method == "item/started":
                item = params.get("item") if isinstance(params.get("item"), dict) else {}
                item_type = str(item.get("type") or "")
                item_id = str(item.get("id") or "")
                if item_type in TOOL_ITEM_TYPES:
                    if streamed_text_parts:
                        completed_agent_messages.append("".join(streamed_text_parts))
                        streamed_text_parts.clear()
                    await flush_interim_messages(advance_reasoning=True)
                    call = tool_call_from_item(item)
                    invocation_id = await self._store.start(call, None)
                    if item_id:
                        active_invocations[item_id] = (invocation_id, call)
                    if item_type == "fileChange" and item_id:
                        pending_file_changes[item_id] = summarize_file_changes(item.get("changes"))
                return None

            if method == "item/completed":
                item = params.get("item") if isinstance(params.get("item"), dict) else {}
                item_type = str(item.get("type") or "")
                item_id = str(item.get("id") or "")

                if item_type == "reasoning":
                    if completed_agent_messages or step_has_reasoning:
                        await flush_interim_messages(advance_reasoning=True)
                    summary_list = item.get("summary") if isinstance(item.get("summary"), list) else []
                    content_list = item.get("content") if isinstance(item.get("content"), list) else []
                    parts: list[str] = []
                    for part in (*summary_list, *content_list):
                        if isinstance(part, str) and part:
                            parts.append(part)
                        elif isinstance(part, dict) and isinstance(part.get("text"), str) and part["text"]:
                            parts.append(part["text"])
                    combined_reasoning = "\n".join(parts) or "".join(reasoning_parts)
                    reasoning_parts.clear()
                    if combined_reasoning:
                        if recorded_reasoning is not None:
                            recorded_reasoning.append(combined_reasoning[:16000])
                        await self._store.emit(
                            "reasoning.completed",
                            {"text": combined_reasoning[:16000], "turn": step_turn},
                        )
                        step_has_reasoning = True
                    return None

                if item_type == "agentMessage":
                    if completed_agent_messages:
                        await flush_interim_messages()
                    text = str(item.get("text") or "") or "".join(streamed_text_parts)
                    streamed_text_parts.clear()
                    if has_turn_aborted_marker(text):
                        if is_token_cancelled(token):
                            return RuntimeOutcome("cancelled", "cancelled")
                        return RuntimeOutcome(
                            "interrupted", "interrupted", error_details={"reason": "codex_turn_aborted"}
                        )
                    completed_agent_messages.append(text)
                    return None

                if item_type in TOOL_ITEM_TYPES:
                    if streamed_text_parts:
                        completed_agent_messages.append("".join(streamed_text_parts))
                        streamed_text_parts.clear()
                    await flush_interim_messages(advance_reasoning=True)
                    pending_file_changes.pop(item_id, None)
                    projected = project_tool_completion(item)
                    invocation = active_invocations.pop(item_id, None)
                    if invocation is None:
                        inv_id = await self._store.start(projected.call, None)
                        call = projected.call
                    else:
                        inv_id, call = invocation
                    await self._store.finish_tool(
                        inv_id, projected.status, projected.summary_text, projected.error_code
                    )
                    if recorded_tool_calls is not None:
                        recorded_tool_calls.append(call)
                    await self._store.message(ModelMessage("assistant", "", tool_calls=(call,)))
                    await self._store.message(
                        ModelMessage("tool", projected.output_text, tool_call_id=call.id)
                    )
                    if projected.status != "completed" and projected.error_code != "tool_approval_rejected":
                        progress.errors += 1
                        if progress.errors >= budget.max_errors:
                            details = {"reason": "max_errors", "used": progress.errors, "limit": budget.max_errors}
                            await self._store.emit(
                                "budget.exhausted",
                                {"turns": progress.turns, "tokens": progress.tokens, **details},
                            )
                            await self._interrupt_quietly(client, thread_id, turn_id)
                            return RuntimeOutcome("failed", "budget_exhausted", error_details=details)
                    return None

            if method == "turn/completed":
                turn_obj = params.get("turn") if isinstance(params.get("turn"), dict) else {}
                turn_status = str(turn_obj.get("status") or "completed").lower()
                if turn_status == "completed" and not tracker.calls:
                    tracker.incomplete = True
                    if not progress.state.get("codex_usage_incomplete"):
                        progress.state["codex_usage_incomplete"] = True
                        await checkpoint_usage([("runtime.usage_incomplete", {"turn": turn_number})])
                    if budget.max_tokens > 0:
                        return RuntimeOutcome("failed", "runtime_error")
                await flush_interim_messages(keep_last=True)
                final_text = (
                    completed_agent_messages[-1]
                    if completed_agent_messages
                    else "".join(streamed_text_parts)
                )
                if final_text.strip() and not has_turn_aborted_marker(final_text):
                    await self._store.message(ModelMessage("assistant", final_text))
                    await self._store.emit(
                        "message.completed",
                        {"text": final_text, "turn": step_turn},
                    )
                await self._store.emit(
                    "model.completed",
                    {
                        "turn": turn_number,
                        "status": turn_status,
                        "max_context_tokens": self._max_context_tokens,
                        "context_input_tokens": tracker.last_input_tokens,
                        "usage": latest_usage,
                    },
                )
                await self._store.emit("turn.completed", {"turn": turn_number})
                if turn_status == "completed":
                    if is_token_cancelled(token):
                        return RuntimeOutcome("cancelled", "cancelled")
                    return RuntimeOutcome("completed")
                if turn_status == "interrupted":
                    if is_token_cancelled(token):
                        return RuntimeOutcome("cancelled", "cancelled")
                    return RuntimeOutcome(
                        "interrupted", "interrupted", error_details={"reason": "codex_turn_aborted"}
                    )
                err_obj = turn_obj.get("error")
                err_text = str(err_obj) if err_obj is not None else ""
                return RuntimeOutcome("failed", classify_codex_error(err_text, client.stderr_tail()))

            return None

        next_poll = 0.0
        if self._steer_enabled:
            await self._store.emit("runtime.steer_ready", {})
        while True:
            if clock.expired:
                await self._interrupt_quietly(client, thread_id, turn_id)
                details = {"reason": "max_seconds", "used": clock.elapsed, "limit": budget.max_seconds}
                await self._store.emit(
                    "budget.exhausted",
                    {"turns": progress.turns, "tokens": progress.tokens, **details},
                )
                return RuntimeOutcome("failed", "budget_exhausted", error_details=details), "", latest_usage

            if is_token_cancelled(token) and not interrupt_sent:
                interrupt_sent = True
                await self._interrupt_quietly(client, thread_id, turn_id)
                return await self._drain_after_interrupt(client, handle_notification), "", latest_usage

            if self._steer_enabled and time.monotonic() >= next_poll:
                next_poll = time.monotonic() + 0.5
                directive = await self._store.claim_codex_steer()
                if directive:
                    directive_id, text = directive
                    accepted = False
                    if not clock.expired and not is_token_cancelled(token):
                        try:
                            ack = await client.request("turn/steer", {
                                "threadId": thread_id, "expectedTurnId": turn_id,
                                "input": [{"type": "text", "text": text}],
                            }, timeout=min(5.0, clock.remaining), token=token, overload_retries=0)
                            accepted = ack.get("turnId") == turn_id
                        except (CodexAppServerError, TimeoutError):
                            # 回执丢失时无法推断是否已注入，不能重发。
                            pass
                    await self._store.resolve_codex_steer(directive_id, accepted)

            event: AppServerWireEvent | None = await client.next_event(
                timeout=min(0.5, max(0.05, clock.remaining)),
                token=None if interrupt_sent else token,
            )
            if event is None:
                if is_token_cancelled(token) and not interrupt_sent:
                    interrupt_sent = True
                    await self._interrupt_quietly(client, thread_id, turn_id)
                    return await self._drain_after_interrupt(client, handle_notification), "", latest_usage
                continue

            if client.buffer_overflowed and not is_token_cancelled(token):
                return RuntimeOutcome("interrupted", "interrupted",
                                      error_details={"reason": "codex_buffer_overflow"}), "", latest_usage
            if event.kind == "eof":
                # 与正在等待 RPC 时的断流共用诊断，EOF 本身不能证明进程已退出。
                raise CodexTransportClosedError(code=TRANSPORT_CLOSED_CODE, message="stdout closed")

            if event.kind == "server_request":
                if event.payload.get("method") == "item/tool/call" and self._dynamic_handler:
                    params = event.payload.get("params") or {}
                    if (not isinstance(params, dict) or not turn_id or params.get("threadId") != thread_id
                            or params.get("turnId") != turn_id or not isinstance(params.get("callId"), str)
                            or not isinstance(params.get("tool"), str)
                            or params.get("namespace") or not params.get("callId")
                            or params.get("tool") not in {t.name for t in self._dynamic_tools}):
                        await client.respond_error(event.payload["id"], code=-32602, message="tool_not_allowed")
                        continue
                    result = await self._dynamic_handler(params, bridge, token)
                    await client.respond(event.payload["id"], result)
                    continue
                # 先前的 item/started 已按 FIFO 处理。抢读后续事件会丢掉并发审批和 EOF。
                aborted = await handle_codex_server_request(
                    client,
                    event.payload,
                    bridge=bridge,
                    pending_file_changes=pending_file_changes,
                    default_cwd=self._workspace_cwd,
                    token=token,
                )
                if aborted == "cancelled" and not interrupt_sent:
                    interrupt_sent = True
                    await self._interrupt_quietly(client, thread_id, turn_id)
                    return await self._drain_after_interrupt(client, handle_notification), "", latest_usage
                continue

            if event.kind == "notification":
                terminal = await handle_notification(event.payload)
                if terminal is not None:
                    final_ans = (
                        completed_agent_messages[-1]
                        if completed_agent_messages
                        else "".join(streamed_text_parts)
                    )
                    return terminal, "\n\n".join(filter(None, [*interim_messages, final_ans])), latest_usage

    async def _interrupt_quietly(
        self,
        client: AsyncCodexAppServerClient,
        thread_id: str | None,
        turn_id: str | None,
    ) -> None:
        if not client.is_alive() or not thread_id or not turn_id:
            return
        with contextlib.suppress(Exception):
            await client.request(
                "turn/interrupt",
                {"threadId": thread_id, "turnId": turn_id},
                timeout=3.0,
                overload_retries=0,
            )

    async def _drain_after_interrupt(
        self,
        client: AsyncCodexAppServerClient,
        handle_notification: Callable[[dict[str, Any]], Any],
        *,
        grace_seconds: float = 3.0,
    ) -> RuntimeOutcome:
        """Wait briefly for ``turn/completed(status="interrupted")`` before tearing down the subprocess."""
        deadline = time.monotonic() + grace_seconds
        while time.monotonic() < deadline and client.is_alive():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            event = await client.next_event(timeout=min(0.25, remaining))
            if event is None:
                continue
            if event.kind == "eof":
                break
            if event.kind == "server_request":
                rid = event.payload.get("id")
                with contextlib.suppress(Exception):
                    await client.respond(rid, {"decision": "cancel"})
                continue
            if event.kind == "notification":
                outcome = await handle_notification(event.payload)
                if outcome is not None:
                    return outcome
        return RuntimeOutcome("cancelled", "cancelled")

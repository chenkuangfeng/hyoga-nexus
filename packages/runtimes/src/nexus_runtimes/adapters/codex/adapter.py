"""``CodexRuntimeAdapter`` implementing ``AgentRuntime`` over ``codex app-server`` (roadmap step 4)."""
from __future__ import annotations

import asyncio
import contextlib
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
)

from .approvals import CodexApprovalBridgePort, handle_codex_server_request, is_token_cancelled
from .client import (
    OVERLOAD_ERROR_CODE,
    AppServerWireEvent,
    AsyncCodexAppServerClient,
    CodexAppServerError,
    CodexTransportClosedError,
)
from .usage import CodexUsageTracker
from .projector import (
    REASONING_DELTA_METHODS,
    TEXT_DELTA_METHODS,
    TOOL_ITEM_TYPES,
    TOOL_OUTPUT_DELTA_METHODS,
    delta_text,
    extract_thread_id,
    format_history_seed,
    has_turn_aborted_marker,
    notification_belongs_to_turn,
    project_tool_completion,
    split_request_messages,
    summarize_file_changes,
    tool_call_from_item,
)

_AUTH_ERROR_HINTS = (
    "401 unauthorized",
    "unauthorized",
    "invalid_api_key",
    "incorrect api key",
    "authentication",
    "unauthenticated",
    "not authenticated",
    "please log in",
    "please login",
    "invalid_grant",
    "token_expired",
    "expired_token",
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

    async def clear(self) -> None: ...


class CodexDurableStorePort(Protocol):
    """Subset of ``DurableRuntimeStore`` methods used by ``CodexRuntimeAdapter``."""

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


def _classify_codex_error(message: str, stderr_lines: list[str], code: int | None = None) -> str:
    if code == OVERLOAD_ERROR_CODE:
        return "codex_overload"
    combined = (message + "\n" + "\n".join(stderr_lines)).lower()
    if any(hint in combined for hint in _AUTH_ERROR_HINTS):
        return "codex_authentication_failed"
    if "rate limit" in combined or "429" in combined or "too many requests" in combined:
        return "model_rate_limited"
    if "context length" in combined or "context_length_exceeded" in combined or "maximum context" in combined:
        return "model_context_exceeded"
    if "quota" in combined or "insufficient_quota" in combined:
        return "model_quota_exhausted"
    return "runtime_error"


class CodexRuntimeAdapter(AgentRuntime):
    """Executes one Nexus Run against ``codex app-server`` over stdio JSON-RPC 2.0."""

    def __init__(
        self,
        *,
        store: CodexDurableStorePort,
        session_binding: CodexSessionBindingPort,
        approval_bridge: CodexApprovalBridgePort,
        workspace_cwd: str,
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
        client_factory: Callable[..., AsyncCodexAppServerClient] = AsyncCodexAppServerClient,
    ) -> None:
        self._store = store
        self._session_binding = session_binding
        self._approval_bridge = approval_bridge
        self._read_only = approval_bridge.tool_access == "read_only"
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

        developer_instructions, prior_history, user_prompt = split_request_messages(request.messages)
        history_seed = format_history_seed(prior_history)

        client = self._client_factory(
            codex_bin=self._codex_bin,
            codex_home=self._codex_home,
            cwd=self._workspace_cwd,
            extra_args=self._extra_args,
            extra_env=self._extra_env,
            redact_secrets=self._redact_secrets,
        )

        trajectory_id: str | None = None
        turn_number = progress.turns + 1
        attempt_limit = budget.max_model_attempts or max(4, budget.max_rounds * 2)
        thread_id: str | None = None
        turn_id: str | None = None
        latest_usage: dict[str, int] = {}
        final_assistant_text = ""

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
            binding = await self._session_binding.load()
            await client.start()
            await client.initialize(
                timeout=min(self._startup_timeout, max(0.001, clock.remaining)),
                token=token,
            )

            thread_id, resumed = await self._prepare_thread(
                client,
                binding=binding,
                developer_instructions=developer_instructions,
                history_seed=history_seed,
                clock=clock,
                token=token,
            )

            progress.turns = turn_number
            input_estimate = max(1, (len(developer_instructions.encode("utf-8")) + len(user_prompt.encode("utf-8"))) // 3)
            if hasattr(self._store, "start_trajectory_record"):
                trajectory_id = await self._store.start_trajectory_record(
                    turn_number,
                    progress.model_attempts + 1,
                    input_estimate,
                    {
                        "runtime": "codex",
                        "model": self._model or "codex-default",
                        "max_context_tokens": self._max_context_tokens,
                        "thread_id": thread_id,
                        "sandbox_mode": "read-only" if self._read_only else "workspace-write",
                        "messages": [
                            {"role": "system", "content": f"[Codex developerInstructions: {len(developer_instructions)} chars]"},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                )
            await self._store.emit(
                "model.started",
                {
                    "turn": turn_number,
                    "model": self._model or "codex",
                    "max_context_tokens": self._max_context_tokens,
                },
            )

            turn_params: dict[str, Any] = {
                "threadId": thread_id,
                "input": [{"type": "text", "text": user_prompt}],
            }
            if self._model:
                turn_params["model"] = self._model
            if self._reasoning_effort is not None:
                turn_params["effort"] = self._reasoning_effort

            # 仅提交 Turn 和确认的后续模型调用占模型预算，RPC 过载退避不占。
            await record_attempt()
            turn_resp = await client.request(
                "turn/start",
                turn_params,
                timeout=min(30.0, max(0.001, clock.remaining)),
                token=token,
            )
            turn_obj = turn_resp.get("turn") if isinstance(turn_resp.get("turn"), dict) else {}
            raw_turn_id = turn_obj.get("id") or turn_resp.get("turnId")
            turn_id = str(raw_turn_id) if raw_turn_id else None

            outcome, final_assistant_text, latest_usage = await self._drive_turn_events(
                client,
                thread_id=thread_id,
                turn_id=turn_id,
                turn_number=turn_number,
                tracker=CodexUsageTracker(resumed=resumed),
                attempt_limit=attempt_limit,
                budget=budget,
                progress=progress,
                clock=clock,
                bridge=bridge,
                token=token,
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
            cancelled = is_token_cancelled(token)
            outcome = RuntimeOutcome(
                "cancelled" if cancelled else "interrupted",
                "cancelled" if cancelled else "interrupted",
                error_details={} if cancelled else {"reason": "codex_stream_closed"},
            )
            return outcome
        except CodexAppServerError as exc:
            code = _classify_codex_error(exc.message, client.stderr_tail(), exc.code)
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
            progress.active_seconds = clock.elapsed
            if trajectory_id is not None and hasattr(self._store, "finish_trajectory_record"):
                traj_status = "completed" if "outcome" in locals() and outcome.status == "completed" else "failed"
                traj_err = None if traj_status == "completed" else (locals().get("outcome").error_code if "outcome" in locals() else "runtime_error")
                with contextlib.suppress(Exception):
                    await self._store.finish_trajectory_record(
                        trajectory_id,
                        status=traj_status,
                        response_snapshot={
                            "runtime": "codex",
                            "thread_id": thread_id,
                            "turn_id": turn_id,
                            "content": final_assistant_text[:4000],
                            "total_tokens": latest_usage.get("total_tokens"),
                        },
                        usage=latest_usage,
                        run_total_tokens=progress.tokens if progress.tokens > 0 else latest_usage.get("total_tokens"),
                        error_code=traj_err,
                    )
            with contextlib.suppress(Exception):
                await self._store.save_progress(progress)
            await client.close()

    async def _prepare_thread(
        self,
        client: AsyncCodexAppServerClient,
        *,
        binding: CodexSessionBindingState | None = None,
        developer_instructions: str,
        history_seed: str,
        clock: _ActiveClock,
        token: CancellationTokenPort,
    ) -> tuple[str, bool]:
        if binding is None:
            binding = await self._session_binding.load()
        base_params: dict[str, Any] = {
            "cwd": self._workspace_cwd,
            "personality": "none",
        }
        if self._read_only:
            base_params.update(sandbox="read-only", approvalPolicy="never")

        def checked_thread_id(response: dict[str, Any]) -> str | None:
            """恢复或分支可能继承先前策略，未确认只读时不得发起 Turn。"""
            if self._read_only:
                policy = response.get("sandbox")
                if (not isinstance(policy, dict) or policy.get("type") != "readOnly"
                        or policy.get("networkAccess", False) is not False
                        or response.get("approvalPolicy") != "never"):
                    raise RuntimeFault("runtime_unavailable")
            return extract_thread_id(response)

        if developer_instructions:
            base_params["developerInstructions"] = developer_instructions
        if self._model:
            base_params["model"] = self._model
        if self._model_provider:
            base_params["modelProvider"] = self._model_provider

        if binding.pending_fork_from_thread_id:
            source_tid = binding.pending_fork_from_thread_id
            fork_params = {k: v for k, v in base_params.items() if k != "personality"}
            fork_params["threadId"] = source_tid
            try:
                fork_res = await client.request(
                    "thread/fork",
                    fork_params,
                    timeout=min(self._startup_timeout, max(0.001, clock.remaining)),
                    token=token,
                )
                forked_tid = checked_thread_id(fork_res)
                if forked_tid:
                    await self._session_binding.save(forked_tid, forked_from=source_tid)
                    return forked_tid, True
            except CodexAppServerError:
                await self._store.emit(
                    "runtime.thread_restarted",
                    {"reason": "fork_failed", "source_thread_id": source_tid[:24]},
                )

        if binding.external_thread_id:
            wanted = binding.external_thread_id
            try:
                resume_res = await client.request(
                    "thread/resume",
                    {"threadId": wanted, **base_params},
                    timeout=min(self._startup_timeout, max(0.001, clock.remaining)),
                    token=token,
                )
                resumed_tid = checked_thread_id(resume_res)
                if resumed_tid == wanted:
                    return wanted, True
            except CodexAppServerError:
                pass
            await self._session_binding.clear()
            await self._store.emit("runtime.thread_restarted", {"reason": "resume_failed"})

        start_params = dict(base_params)
        if history_seed:
            combined = "\n\n".join(p for p in (developer_instructions, history_seed) if p)
            start_params["developerInstructions"] = combined
        start_res = await client.request(
            "thread/start",
            start_params,
            timeout=min(self._startup_timeout, max(0.001, clock.remaining)),
            token=token,
        )
        new_tid = checked_thread_id(start_res)
        if not new_tid:
            raise CodexAppServerError(code=-32603, message="thread/start returned no thread id")
        await self._session_binding.save(new_tid)
        return new_tid, False

    async def _drive_turn_events(
        self,
        client: AsyncCodexAppServerClient,
        *,
        thread_id: str,
        turn_id: str | None,
        turn_number: int,
        tracker: CodexUsageTracker,
        attempt_limit: int,
        budget: ExecutionBudget,
        progress: RuntimeProgress,
        clock: _ActiveClock,
        bridge: CodexApprovalBridgePort,
        token: CancellationTokenPort,
    ) -> tuple[RuntimeOutcome, str, dict[str, int]]:
        active_invocations: dict[str, tuple[str, ToolCall]] = {}  # item_id -> (invocation_id, call)
        pending_file_changes: dict[str, str] = {}
        completed_agent_messages: list[str] = []
        streamed_text_parts: list[str] = []
        reasoning_parts: list[str] = []
        latest_usage: dict[str, int] = {}
        base_tokens = progress.tokens
        started = False
        interrupt_sent = False

        async def persist_interim_messages() -> None:
            while len(completed_agent_messages) > 1:
                interim_text = completed_agent_messages.pop(0)
                if interim_text.strip():
                    await self._store.message(ModelMessage("assistant", interim_text))

        async def handle_notification(note: dict[str, Any]) -> RuntimeOutcome | None:
            nonlocal turn_id, latest_usage, started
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
                    streamed_text_parts.append(chunk)
                    await self._store.emit("message.delta", {"delta": chunk, "turn": turn_number})
                return None

            if method in REASONING_DELTA_METHODS:
                chunk = delta_text(params)
                if chunk:
                    reasoning_parts.append(chunk)
                    await self._store.emit("reasoning.delta", {"delta": chunk, "turn": turn_number})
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
                if tracker.incomplete and not progress.state.get("codex_usage_incomplete"):
                    progress.state["codex_usage_incomplete"] = True
                    await self._store.emit("runtime.usage_incomplete", {"turn": turn_number})
                if usage is not None:
                    latest_usage = usage
                    if tracker.calls > 1:
                        progress.model_attempts += 1
                    progress.tokens = base_tokens + usage["total_tokens"]
                    await self._store.emit(
                        "usage.updated",
                        {"turn": turn_number, **usage, "run_total_tokens": progress.tokens},
                    )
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

            if method == "item/started":
                item = params.get("item") if isinstance(params.get("item"), dict) else {}
                item_type = str(item.get("type") or "")
                item_id = str(item.get("id") or "")
                if item_type in TOOL_ITEM_TYPES:
                    await persist_interim_messages()
                    if completed_agent_messages:
                        interim_text = completed_agent_messages.pop(0)
                        if interim_text.strip():
                            await self._store.message(ModelMessage("assistant", interim_text))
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
                    summary_list = item.get("summary") if isinstance(item.get("summary"), list) else []
                    content_list = item.get("content") if isinstance(item.get("content"), list) else []
                    combined_reasoning = "\n".join(
                        str(part) for part in (*summary_list, *content_list) if isinstance(part, str) and part
                    ) or "".join(reasoning_parts)
                    reasoning_parts.clear()
                    if combined_reasoning:
                        await self._store.emit(
                            "reasoning.completed",
                            {"content": combined_reasoning[:16000], "turn": turn_number},
                        )
                    return None

                if item_type == "agentMessage":
                    text = str(item.get("text") or "")
                    streamed_text_parts.clear()
                    if has_turn_aborted_marker(text):
                        if is_token_cancelled(token):
                            return RuntimeOutcome("cancelled", "cancelled")
                        return RuntimeOutcome(
                            "interrupted", "interrupted", error_details={"reason": "codex_turn_aborted"}
                        )
                    completed_agent_messages.append(text)
                    await self._store.emit(
                        "message.completed",
                        {"content": text, "turn": turn_number, "interim": True},
                    )
                    return None

                if item_type in TOOL_ITEM_TYPES:
                    pending_file_changes.pop(item_id, None)
                    projected = project_tool_completion(item)
                    started = active_invocations.pop(item_id, None)
                    if started is None:
                        inv_id = await self._store.start(projected.call, None)
                        call = projected.call
                    else:
                        inv_id, call = started
                    await self._store.finish_tool(
                        inv_id, projected.status, projected.summary_text, projected.error_code
                    )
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
                await persist_interim_messages()
                final_text = (
                    completed_agent_messages[-1]
                    if completed_agent_messages
                    else "".join(streamed_text_parts)
                )
                if final_text.strip() and not has_turn_aborted_marker(final_text):
                    await self._store.message(ModelMessage("assistant", final_text))
                    await self._store.emit(
                        "message.completed",
                        {"content": final_text, "turn": turn_number, "interim": False},
                    )
                await self._store.emit(
                    "model.completed",
                    {
                        "turn": turn_number,
                        "status": turn_status,
                        "max_context_tokens": self._max_context_tokens,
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
                return RuntimeOutcome("failed", _classify_codex_error(err_text, client.stderr_tail()))

            return None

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

            if event.kind == "eof":
                if is_token_cancelled(token):
                    return RuntimeOutcome("cancelled", "cancelled"), "", latest_usage
                return (
                    RuntimeOutcome("interrupted", "interrupted", error_details={"reason": "codex_process_exited"}),
                    "",
                    latest_usage,
                )

            if event.kind == "server_request":
                # Drain already-queued item/started events first so pending_file_changes is populated.
                for queued in client.drain_nowait(limit=8):
                    if queued.kind == "notification":
                        early = await handle_notification(queued.payload)
                        if early is not None:
                            final_ans = completed_agent_messages[-1] if completed_agent_messages else ""
                            return early, final_ans, latest_usage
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
                    return terminal, final_ans, latest_usage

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

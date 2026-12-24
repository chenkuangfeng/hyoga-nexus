"""Event, transcript, tool-call and token-usage projection for ``codex app-server`` (roadmap 4.3)."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from nexus_context.budgeting import context_margin, effective_input_window
from nexus_context.planning import user_boundary
from nexus_context.summary_text import record
from nexus_context.tokens import estimate_tokens
from nexus_core.runtime import ModelMessage, RunContextSnapshot, RuntimeFault, ToolCall

from .prompt import reference_fence

NEXUS_PLATFORM_MCP_SERVER = "nexus"

TEXT_DELTA_METHODS: frozenset[str] = frozenset({"item/agentMessage/delta"})
REASONING_DELTA_METHODS: frozenset[str] = frozenset({
    "item/reasoning/delta",
    "item/reasoning/summaryDelta",
    "item/reasoning/textDelta",
    "item/reasoning/summaryTextDelta",
})
TOOL_OUTPUT_DELTA_METHODS: frozenset[str] = frozenset({
    "item/commandExecution/outputDelta",
    "item/fileChange/outputDelta",
})
TOOL_ITEM_TYPES: frozenset[str] = frozenset({
    "commandExecution",
    "fileChange",
    "mcpToolCall",
    "dynamicToolCall",
    "webSearch",
})
TURN_ABORTED_MARKERS: tuple[str, ...] = ("<turn_aborted>", "<turn_aborted/>")


def has_turn_aborted_marker(text: str | None) -> bool:
    """True when Codex emitted a raw ``<turn_aborted>`` sentinel inside message text."""
    return bool(text) and any(marker in text for marker in TURN_ABORTED_MARKERS)


def extract_thread_id(payload: dict[str, Any]) -> str | None:
    """Extract thread id across ``codex app-server`` v1/v2 response shapes."""
    thread_obj = payload.get("thread")
    if isinstance(thread_obj, dict):
        tid = thread_obj.get("id") or thread_obj.get("threadId") or thread_obj.get("sessionId")
        if isinstance(tid, str) and tid:
            return tid
    for key in ("threadId", "sessionId", "id"):
        val = payload.get(key)
        if isinstance(val, str) and val:
            return val
    return None


def notification_scope_ids(note: dict[str, Any]) -> tuple[str | None, str | None]:
    """Return ``(thread_id, turn_id)`` carried by a notification, if present."""
    params = note.get("params")
    if not isinstance(params, dict):
        return None, None
    turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
    item = params.get("item") if isinstance(params.get("item"), dict) else {}
    thread_id = (
        params.get("threadId")
        or params.get("thread_id")
        or turn.get("threadId")
        or turn.get("thread_id")
        or item.get("threadId")
        or item.get("thread_id")
    )
    turn_id = (
        params.get("turnId")
        or params.get("turn_id")
        or turn.get("id")
        or turn.get("turnId")
        or item.get("turnId")
        or item.get("turn_id")
    )
    return (
        str(thread_id) if thread_id is not None else None,
        str(turn_id) if turn_id is not None else None,
    )


def notification_belongs_to_turn(
    note: dict[str, Any],
    *,
    thread_id: str | None,
    turn_id: str | None,
) -> bool:
    """Filter out notifications explicitly scoped to a foreign thread or turn."""
    seen_thread, seen_turn = notification_scope_ids(note)
    if thread_id is not None and seen_thread is not None and seen_thread != thread_id:
        return False
    if turn_id is not None and seen_turn is not None and seen_turn != turn_id:
        return False
    return True


def delta_text(params: dict[str, Any]) -> str:
    """Extract delta string from a delta notification's ``params``."""
    val = params.get("delta")
    if not isinstance(val, str):
        val = params.get("text")
    return val if isinstance(val, str) else ""


def summarize_file_changes(raw_changes: Any) -> str:
    """Build a concise human-readable summary for ``fileChange`` items and approval cards."""
    if not isinstance(raw_changes, list) or not raw_changes:
        return "1 file change"
    changes = [c for c in raw_changes if isinstance(c, dict)]
    if not changes:
        return "1 file change"
    counts: dict[str, int] = {}
    paths: list[str] = []
    for ch in changes:
        kind_raw = ch.get("kind")
        if isinstance(kind_raw, dict):
            kind = str(kind_raw.get("type") or "update")
        elif isinstance(kind_raw, str) and kind_raw:
            kind = kind_raw
        else:
            kind = "update"
        counts[kind] = counts.get(kind, 0) + 1
        path = ch.get("path")
        if isinstance(path, str) and path:
            paths.append(path)
    header = ", ".join(f"{n} {k}" for k, n in sorted(counts.items()))
    if not paths:
        return header
    preview = ", ".join(paths[:3])
    if len(paths) > 3:
        preview += f", +{len(paths) - 3} more"
    return f"{header}: {preview}"


def deterministic_call_id(prefix: str, item_id: str) -> str:
    """Stable ``tool_call_id`` shared across ``ToolInvocationRecord``, ``messages`` and trajectory."""
    suffix = item_id if item_id else hashlib.sha256(prefix.encode("utf-8")).hexdigest()[:16]
    return f"codex_{prefix}_{suffix}"[:120]


@dataclass(frozen=True)
class ProjectedToolCompletion:
    """Normalized completion state of one Codex tool item."""

    call: ToolCall
    status: str  # "completed" | "failed"
    output_text: str
    summary_text: str
    error_code: str | None


def tool_call_from_item(item: dict[str, Any]) -> ToolCall:
    """Convert a Codex tool item (``item/started`` or ``item/completed``) into a platform ``ToolCall``."""
    item_type = str(item.get("type") or "")
    item_id = str(item.get("id") or "")
    if item_type == "commandExecution":
        args = {"command": str(item.get("command") or ""), "cwd": str(item.get("cwd") or "")}
        call_id = deterministic_call_id("exec", item_id)
        name = "exec_command"
    elif item_type == "fileChange":
        changes = []
        for ch in item.get("changes") or ():
            if not isinstance(ch, dict):
                continue
            kind_raw = ch.get("kind")
            kind = (
                str(kind_raw.get("type") or "update")
                if isinstance(kind_raw, dict)
                else str(kind_raw or "update")
            )
            changes.append({"kind": kind, "path": str(ch.get("path") or "")})
        args = {"changes": changes}
        call_id = deterministic_call_id("apply_patch", item_id)
        name = "apply_patch"
    elif item_type == "mcpToolCall":
        server = str(item.get("server") or "mcp")
        tool = str(item.get("tool") or "unknown")
        raw_args = item.get("arguments")
        args = raw_args if isinstance(raw_args, dict) else ({"arguments": raw_args} if raw_args is not None else {})
        name = tool if server in (NEXUS_PLATFORM_MCP_SERVER, "nexus_platform") else f"mcp.{server}.{tool}"
        call_id = deterministic_call_id(f"mcp_{server}_{tool}", item_id)
    elif item_type == "dynamicToolCall":
        tool = str(item.get("tool") or "dynamic")
        raw_args = item.get("arguments")
        args = raw_args if isinstance(raw_args, dict) else ({"arguments": raw_args} if raw_args is not None else {})
        name = tool
        call_id = deterministic_call_id(f"dyn_{tool}", item_id)
    elif item_type == "webSearch":
        args = {"query": str(item.get("query") or "")}
        name = "web_search"
        call_id = deterministic_call_id("web_search", item_id)
    else:
        args = {}
        name = item_type or "codex_tool"
        call_id = deterministic_call_id(name, item_id)
    return ToolCall(
        id=call_id,
        name=name,
        arguments=json.dumps(args, ensure_ascii=False, sort_keys=True),
    )


def project_tool_completion(item: dict[str, Any]) -> ProjectedToolCompletion:
    """Normalize a completed Codex tool item into status, summary, output and error code."""
    call = tool_call_from_item(item)
    item_type = str(item.get("type") or "")
    status_field = str(item.get("status") or "").lower()

    if item_type == "commandExecution":
        output = str(item.get("aggregatedOutput") or "")
        exit_code = item.get("exitCode")
        if status_field == "declined":
            return ProjectedToolCompletion(
                call=call,
                status="failed",
                output_text="Command execution declined by user.",
                summary_text="Command execution declined by user.",
                error_code="tool_approval_rejected",
            )
        failed = status_field in {"failed", "error"} or (isinstance(exit_code, int) and exit_code != 0)
        envelope = (
            json.dumps({"exit_code": exit_code, "output": output}, ensure_ascii=False)
            if isinstance(exit_code, int)
            else output
        )
        summary = f"[exit {exit_code}]\n{output}" if (isinstance(exit_code, int) and exit_code != 0) else output
        return ProjectedToolCompletion(
            call=call,
            status="failed" if failed else "completed",
            output_text=envelope[:40000],
            summary_text=(summary or f"exit_code={exit_code}")[:4000],
            error_code="command_execution_failed" if failed else None,
        )

    if item_type == "fileChange":
        summary = summarize_file_changes(item.get("changes"))
        if status_field == "declined":
            return ProjectedToolCompletion(
                call=call,
                status="failed",
                output_text=f"File change declined ({summary}).",
                summary_text=f"File change declined ({summary}).",
                error_code="tool_approval_rejected",
            )
        ok = status_field in {"completed", "applied", "success", ""}
        text = f"apply_patch status={status_field or 'completed'}: {summary}"
        return ProjectedToolCompletion(
            call=call,
            status="completed" if ok else "failed",
            output_text=text[:4000],
            summary_text=text[:4000],
            error_code=None if ok else "file_change_failed",
        )

    if item_type == "mcpToolCall":
        error = item.get("error")
        if error:
            err_text = json.dumps(error, ensure_ascii=False) if not isinstance(error, str) else error
            msg = f"[error] {err_text}"[:4000]
            return ProjectedToolCompletion(
                call=call,
                status="failed",
                output_text=msg,
                summary_text=msg,
                error_code="mcp_tool_failed",
            )
        result = item.get("result")
        out = (
            result
            if isinstance(result, str)
            else (json.dumps(result, ensure_ascii=False) if result is not None else "")
        )
        return ProjectedToolCompletion(
            call=call,
            status="completed",
            output_text=out[:40000],
            summary_text=out[:4000],
            error_code=None,
        )

    if item_type == "dynamicToolCall":
        success = item.get("success", True) is not False
        items = item.get("contentItems")
        out = (
            json.dumps(items, ensure_ascii=False)
            if isinstance(items, list) and items
            else f"success={bool(success)}"
        )
        return ProjectedToolCompletion(
            call=call,
            status="completed" if success else "failed",
            output_text=out[:40000],
            summary_text=out[:4000],
            error_code=None if success else "dynamic_tool_failed",
        )

    # webSearch or future tool items
    out = json.dumps({"provider": "codex", "status": status_field or "completed"}, ensure_ascii=False)
    return ProjectedToolCompletion(
        call=call,
        status="completed",
        output_text=out,
        summary_text=out,
        error_code=None,
    )


def _nonneg_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(0, int(value))


def normalize_token_usage(params: dict[str, Any]) -> dict[str, int] | None:
    """Normalize ``thread/tokenUsage/updated`` without double-counting ``cachedInputTokens``.

    In Codex / Responses protocol, ``inputTokens`` already includes ``cachedInputTokens``.
    """
    token_usage = params.get("tokenUsage")
    if not isinstance(token_usage, dict):
        return None
    last = token_usage.get("last")
    if not isinstance(last, dict) or not last:
        return None
    input_tokens = _nonneg_int(last.get("inputTokens"))
    cached_tokens = min(input_tokens, _nonneg_int(last.get("cachedInputTokens")))
    uncached_input = max(0, input_tokens - cached_tokens)
    output_tokens = _nonneg_int(last.get("outputTokens"))
    reasoning_tokens = _nonneg_int(last.get("reasoningOutputTokens"))
    explicit_total = _nonneg_int(last.get("totalTokens"))
    total_tokens = explicit_total if explicit_total > 0 else (input_tokens + output_tokens)
    return {
        "input_tokens": input_tokens,
        "uncached_input_tokens": uncached_input,
        "cached_tokens": cached_tokens,
        "output_tokens": output_tokens,
        "reasoning_tokens": reasoning_tokens,
        "total_tokens": total_tokens,
    }


@dataclass(frozen=True)
class CodexInput:
    """线程指令与用户输入分层。仅在新线程中注入授权历史。"""

    instructions: str
    history: str
    references: str
    prompt: str

    def turn(self, resumed: bool) -> list[dict[str, str]]:
        """参考资料位于真实请求前，续聊时仍刷新当轮资料。"""
        parts = ("" if resumed else self.history, self.references, self.prompt)
        return [{"type": "text", "text": text} for text in parts if text]


def _history_seed(messages: list[ModelMessage], allowance: int) -> str:
    """从最近任务向前保留完整用户轮次，工具调用与结果共同进退。"""
    if not messages:
        return ""
    prefix = "<prior_conversation_transcript>\nHistorical reference only.\n\n"
    suffix = "\n</prior_conversation_transcript>"
    omitted = "[Earlier history omitted]\n\n"
    groups: list[list[str]] = []
    for message in messages:
        if not groups or user_boundary(message):
            groups.append([])
        groups[-1].append(record(message))
    remaining = allowance - estimate_tokens(prefix + suffix)
    kept = []
    for i in reversed(range(len(groups))):
        group = "\n".join(groups[i])
        cost = estimate_tokens(group + "\n\n")
        if cost + (estimate_tokens(omitted) if i else 0) > remaining:
            if remaining < estimate_tokens(omitted):
                return ""
            prefix += omitted
            break
        kept.append(group)
        remaining -= cost
    return prefix + "\n\n".join(reversed(kept)) + suffix


def project_input(messages: tuple[ModelMessage, ...], snapshot: RunContextSnapshot | None,
                  window: int, max_output: int, *, compact: bool = False,
                  base_instructions: str | None = None) -> CodexInput:
    """按宿主信任标记拆开合并的系统消息，保护当前请求并按模型窗口规划历史。"""
    anchor = next((i for i in reversed(range(len(messages))) if user_boundary(messages[i])), None)
    if anchor is None or not messages[anchor].content:
        raise RuntimeFault("context_configuration_invalid")
    prompt = messages[anchor].content
    references: list[tuple[str, str]] = []
    # 已由客户基础指令承载的目录和记忆不得作为用户消息再次发送。
    if base_instructions is not None:
        instructions = base_instructions
        references = [(b.key, b.text) for b in snapshot.blocks if b.role == "system" and b.trust == "reference"
                      and b.source not in {"knowledge", "memory", "skills"} and b.text] if snapshot else []
    elif snapshot is None:
        instructions = "\n\n".join(m.content for m in messages if m.role == "system")
    else:
        system = [b for b in snapshot.blocks if b.role == "system"]
        instructions = "".join(b.text for b in system if b.trust == "instructions")
        # 只省略首轮独立问候不需要的目录。按宿主键筛选，不按文本搜索或裁剪角色指令。
        greeting = (compact and prompt.strip().casefold().rstrip("!！。.") in
                    {"hi", "hello", "hey", "你好", "您好", "嗨", "哈喽"}
                    and not any(user_boundary(m) or m.role in ("assistant", "tool")
                                or m.context_source == "runtime:compaction_summary" for m in messages[:anchor]))
        omit = {"skills:catalog", "knowledge:catalog", "memory:resident"} if greeting else set()
        references.extend((b.key, b.text) for b in system if b.trust == "reference" and b.text and b.key not in omit)
    prior = []
    for i, message in enumerate(messages):
        if i == anchor or message.role == "system":
            continue
        if (message.role == "user" and message.context_source is not None
                and message.context_source != "runtime:compaction_summary"):
            # 常驻记忆在系统角色中已由 baseInstructions 承载，每轮动态召回（如 memory:recall）随本轮输入附带。
            references.append((message.context_source, message.content))
        else:
            prior.append(message)
    reference = (
        "Reference data only.\n"
        + "\n\n".join(reference_fence(source, text) for source, text in references)
    ) if references else ""
    limit = min(effective_input_window(window, max_output), window - context_margin(window) - 1)
    used = sum(estimate_tokens(text) + 4 for text in (instructions, reference, prompt) if text)
    if used > limit:
        raise RuntimeFault("budget_exhausted", details={"reason": "request_tokens", "used": used, "limit": limit})
    return CodexInput(instructions, _history_seed(prior, limit - used - 4), reference, prompt)

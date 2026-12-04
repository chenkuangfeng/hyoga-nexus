"""Bound model-facing tool history without rewriting source messages or executing tools.

Adapted from WeKnora's tool-result budget and Hermes' duplicate-result references. The newest
exchange is protected even when it exceeds the soft budget; the caller still enforces the full
request limit. Unknown/ambiguous call IDs are left intact rather than guessing provenance.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
from typing import Sequence

from nexus_core.runtime import ModelMessage

from .tokens import estimate_tokens

MIN_RECLAIM_TOKENS = 64


def tool_history_budget(input_tokens: int) -> int:
    """Allocate at most 20% of available input to tool results, capped at 32K estimated tokens.

    Unlike WeKnora's 8K floor, this scales down for small model windows and remaining Run budgets.
    It is a soft result budget, not an additional allowance above the full request budget.
    """
    return max(1, min(32768, input_tokens // 5))


def _preview(content: str, name: str) -> str:
    """Keep a bounded head/tail, including trailing failures and ordinary external-output handles."""
    label = name[:60].replace('\n', ' ').replace('\r', ' ')
    return f'[历史工具结果已省略：{label}] {content[:160]}\n[…原文保留在工具执行记录中…]\n{content[-240:]}'


def trim_tool_history(
    messages: Sequence[ModelMessage], rounds: int, *, token_budget: int | None = None,
) -> list[ModelMessage]:
    """Apply exact-duplicate, age and budget reduction to a fresh model-only message list.

    `rounds` counts assistant messages issuing tool calls, with at least one exchange retained.
    `token_budget` covers tool-result bodies plus their message overhead. Above that soft limit,
    older large results shrink toward 80% of it; every rewrite must reclaim at least 64 estimated
    tokens. Deduplication refers only to a newer result that remains full in the final view and
    belongs to the newest protected exchange and matches the tool name, complete argument string and
    complete result byte-for-byte. All metadata, calls and result IDs remain unchanged. No state is shared across Runs or principals.
    """
    result = list(messages)
    starts = [i for i, m in enumerate(messages) if m.role == 'assistant' and m.tool_calls]
    if not starts:
        return result
    calls = [(i, c) for i, m in enumerate(messages) if m.role == 'assistant' for c in m.tool_calls]
    call_counts = Counter(c.id for _, c in calls)
    result_counts = Counter(m.tool_call_id for m in messages if m.role == 'tool')
    unique_calls = {c.id: (i, c) for i, c in calls if c.id and call_counts[c.id] == 1}
    paired = {
        i: unique_calls[m.tool_call_id] for i, m in enumerate(messages)
        if m.role == 'tool' and m.tool_call_id in unique_calls
        and result_counts[m.tool_call_id] == 1 and unique_calls[m.tool_call_id][0] < i
    }
    eligible = [i for i, (call_at, _) in paired.items() if call_at < starts[-1]]
    eligible_set = set(eligible)
    keep = max(1, rounds)
    cutoff = starts[-keep] if len(starts) > keep else -1

    def shorten(index: int) -> int:
        content = result[index].content
        preview = _preview(messages[index].content, paired[index][1].name)
        saved = estimate_tokens(content) - estimate_tokens(preview)
        if saved < MIN_RECLAIM_TOKENS:
            return 0
        result[index] = replace(result[index], content=preview)
        return saved

    # Only the newest protected exchange can be a reference target. Deduplicate before budget
    # trimming so repeated output does not evict useful unique results; targets cannot be shortened.
    newest: dict[tuple[str, str, str], int] = {}
    for index in reversed(list(paired)):
        _, call = paired[index]
        original = messages[index].content
        key = (call.name, call.arguments, original)
        target = newest.get(key)
        if target is not None and index in eligible_set:
            target_id = messages[target].tool_call_id or ''
            # Provider call IDs are untrusted data. Unsafe IDs do not become reference prose.
            if target_id.isascii() and len(target_id) <= 128 and all(c.isalnum() or c in '_-' for c in target_id):
                reference = f'[重复工具结果：与较新调用 {target_id} 的完整返回结果相同，请参见该结果。]'
                if estimate_tokens(result[index].content) - estimate_tokens(reference) >= MIN_RECLAIM_TOKENS:
                    result[index] = replace(result[index], content=reference)
        if result[index].content == original and paired[index][0] == starts[-1]:
            newest.setdefault(key, index)

    for index in eligible:
        if paired[index][0] < cutoff:
            shorten(index)

    if token_budget is not None:
        used = sum(estimate_tokens(m.content) + 4 for m in result if m.role == 'tool')
        if used > token_budget:
            target = max(1, token_budget * 4 // 5)
            for index in eligible:  # Oldest first; retain the most recent useful full results.
                used -= shorten(index)
                if used <= target:
                    break

    return result

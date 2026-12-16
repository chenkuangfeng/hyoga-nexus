"""One source-preserving plan for batch summary and final request fitting.

Only closed assistant/tool groups can cross into the compressed prefix. A long active task keeps
its latest original user message verbatim even when older completed exchanges from that task move.
"""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Sequence
from nexus_core.runtime import ModelMessage
from .tokens import estimate_tokens


def message_tokens(message: ModelMessage) -> int:
    """Use the request estimator including tool arguments and protocol framing."""
    return estimate_tokens(message.content) + 4 + sum(
        estimate_tokens(c.arguments) + estimate_tokens(c.name) + 4 for c in message.tool_calls)


def user_boundary(message: ModelMessage) -> bool:
    """Only host-attributed original user events create task anchors."""
    return message.role == 'user' and message.context_source is None


@dataclass(frozen=True)
class ExchangePlan:
    """An older prefix and protected tail, with optional task anchor carried after the handoff."""
    older: tuple[ModelMessage, ...]
    recent: tuple[ModelMessage, ...]
    split_task: bool = False


def _attached_prefix_start(history: Sequence[ModelMessage], index: int) -> int:
    """Keep host-injected context blocks attached to the current user turn (e.g. memory:recall) with that turn."""
    while index > 0:
        prev = history[index - 1]
        if prev.context_source is not None and prev.context_source != 'runtime:compaction_summary':
            index -= 1
            continue
        break
    return index


def _build_plan(history: Sequence[ModelMessage], older: tuple[ModelMessage, ...],
                recent: tuple[ModelMessage, ...], split_task: bool = False) -> ExchangePlan:
    """A prefix containing only synthetic host blocks has no real conversation exchange to summarize."""
    if not older or all(m.context_source is not None for m in older):
        return ExchangePlan((), tuple(history))
    return ExchangePlan(older, recent, split_task)


def plan_exchanges(messages: Sequence[ModelMessage], tail_tokens: int) -> ExchangePlan:
    """Choose an atomic boundary; malformed/unfinished tool groups are retained conservatively."""
    history = list(messages[1:])
    if not history:
        return ExchangePlan((), ())
    latest = max((i for i, m in enumerate(history) if user_boundary(m)), default=0)
    latest_cut = _attached_prefix_start(history, latest)
    # Start only at normal messages or at the owning assistant of a tool batch.
    starts = []
    pending: set[str] = set()
    for i, m in enumerate(history):
        if m.role != 'tool':
            if not pending:
                starts.append(i)
            if m.tool_calls:
                pending = {c.id for c in m.tool_calls}
        elif m.tool_call_id in pending:
            pending.remove(m.tool_call_id)
    # Returned results remain unread until an assistant consumes them; trailing user corrections
    # and host notes are not consumption. Keep the owning batch with that protected tail.
    end = len(history)
    while end and (history[end - 1].role == 'user' or history[end - 1].context_source is not None):
        end -= 1
    unread_start = len(history)
    if end and history[end - 1].role == 'tool':
        unread_start = end - 1
        while unread_start and history[unread_start - 1].role == 'tool':
            unread_start -= 1
        if unread_start and history[unread_start - 1].tool_calls:
            unread_start -= 1
    # Normal user-turn boundaries stay preferred when they fit.
    if sum(message_tokens(m) for m in history[latest:]) <= tail_tokens:
        cut = min(latest_cut, unread_start)
        # Avoid splitting a prior unread call from a trailing user correction.
        if pending:
            owner = max((i for i, m in enumerate(history) if m.tool_calls), default=latest_cut)
            cut = min(cut, owner)
        return _build_plan(history, tuple(history[:cut]), tuple(history[cut:]))
    used, cut = 0, len(history)
    for start, end in reversed(list(zip(starts, starts[1:] + [len(history)]))):
        cost = sum(message_tokens(m) for m in history[start:end])
        if cut != len(history) and used + cost > max(1, tail_tokens):
            break
        used += cost
        cut = start
    cut = align_tool_boundary(history, min(cut, unread_start))
    if cut >= len(history) or cut <= latest + 1:
        # Moving only the task anchor into a summary duplicates it in ``recent``
        # and cannot reclaim evidence. Wait for a completed older exchange instead.
        return _build_plan(history, tuple(history[:latest_cut]), tuple(history[latest_cut:]))
    # Never move the newest user message itself, or an unresolved owning call, into a prose-only tail.
    if pending:
        owner = max((i for i, m in enumerate(history) if m.tool_calls), default=cut)
        cut = min(cut, owner)
    if cut <= latest + 1:
        return _build_plan(history, tuple(history[:latest_cut]), tuple(history[latest_cut:]))
    return _build_plan(history, tuple(history[:cut]), (history[latest], *history[cut:]), True)


def align_tool_boundary(messages: Sequence[ModelMessage], cut: int) -> int:
    """Move a boundary before its owning tool call; ambiguous outstanding calls remain protected."""
    owners: dict[str, int] = {}
    for i, message in enumerate(messages[:cut]):
        for call in message.tool_calls:
            owners[call.id] = i
        if message.role == 'tool':
            owners.pop(message.tool_call_id, None)
    return min([cut, *owners.values()])

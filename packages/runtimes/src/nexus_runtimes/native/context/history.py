"""Deterministic history compaction: retain complete recent tool exchanges."""
from __future__ import annotations

from nexus_core.runtime import ModelMessage, RuntimeFault
from .summary_text import fallback_handoff
from .planning import plan_exchanges, user_boundary


def is_user_boundary(message: ModelMessage) -> bool:
    """Only original user/history messages start a task, never model-only reference blocks."""
    return user_boundary(message)


def _estimated_tokens(messages: tuple[ModelMessage, ...]) -> int:
    """Use the same conservative UTF-8 approximation as model request fitting."""
    return sum((len(message.content.encode('utf-8')) + 2) // 3 + 4
               + sum((len(call.arguments.encode('utf-8')) + len(call.name.encode('utf-8')) + 2) // 3 + 4
                     for call in message.tool_calls) for message in messages)


def compact_history(messages: tuple[ModelMessage, ...], limit: int) -> tuple[tuple[ModelMessage, ...], int]:
    """Older turns become labelled excerpts; original messages remain in platform storage.

    Boundaries start at user messages so assistant tool calls and tool results are never
    orphaned. The most recent user/assistant/tool group is always kept in full.
    """
    if _estimated_tokens(messages) <= limit:
        return messages, 0
    system = messages[0]
    # Prefer a small protected tail; retry with a larger handoff envelope if the target is too tight.
    plan = plan_exchanges(messages, max(64, limit // 2))
    older, recent = plan.older, plan.recent
    if older:
        available = max(0, limit - _estimated_tokens((system, *recent)) - 4)
        try:
            text = fallback_handoff(older, min(2600, available))
        except RuntimeFault:
            text = ''
        if text:
            summary = ModelMessage('user', text, context_source='runtime:compaction_summary')
            result = (system, summary, *recent)
            if _estimated_tokens(result) <= limit:
                return result, len(older)
    raise RuntimeFault('model_context_exceeded')


def resolve_incomplete_exchanges(messages: tuple[ModelMessage, ...]) -> tuple[ModelMessage, ...]:
    """Explain missing results after interruption without re-executing an invocation."""
    output = []
    pending = {}
    for message in messages:
        if message.role != 'tool' and pending:
            output.extend(ModelMessage('tool', 'interrupted: outcome unknown; operation was not replayed',
                                       tool_call_id=call_id) for call_id in pending)
            pending.clear()
        if message.role == 'tool':
            if message.tool_call_id not in pending:
                continue
            pending.pop(message.tool_call_id)
        output.append(message)
        if message.tool_calls:
            pending = {call.id: call for call in message.tool_calls}
    output.extend(ModelMessage('tool', 'interrupted: outcome unknown; operation was not replayed',
                               tool_call_id=call_id) for call_id in pending)
    return tuple(output)

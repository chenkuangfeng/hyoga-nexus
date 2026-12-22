"""Budget-driven wire projections; canonical tool evidence stays intact for later summaries."""
from __future__ import annotations
import json
from dataclasses import replace
from collections.abc import Sequence
from typing import Any

from nexus_core.runtime import ModelMessage
from .planning import message_tokens


def _is_reader_call(call) -> bool:
    """Recognize both canonical v1 reader names and v2 projected read/history calls."""
    if call.name in ('read_tool_output', 'read_conversation'):
        return True
    if call.name not in ('read', 'history'):
        return False
    try:
        args = json.loads(call.arguments or '{}')
    except (ValueError, RecursionError):
        return False
    if not isinstance(args, dict):
        return False
    if call.name == 'read':
        return args.get('mode') == 'output' or 'handle' in args
    return args.get('action') == 'read'


def source_key(message: ModelMessage) -> object:
    """Use durable IDs or the stable invocation ID of an in-memory child result."""
    return message.source_id or (('tool', message.tool_call_id) if message.role == 'tool' else id(message))


class ToolProjection:
    """Project only when a whole request is over budget, never by an inline character threshold."""
    def __init__(self, store: Any) -> None:
        self.store = store
        self.replacements: dict[object, ModelMessage] = {}
        self.originals: dict[int, ModelMessage] = {}
        self.sources: dict[object, ModelMessage] = {}
        self.tried: set[object] = set()

    def apply(self, messages: Sequence[ModelMessage]) -> list[ModelMessage]:
        """Build a wire view without modifying any source message."""
        view = []
        for message in messages:
            key = source_key(message)
            cached = self.replacements.get(key)
            if cached is not None and message != cached and self.sources[key].content != message.content:
                self.replacements.pop(key)
                self.sources.pop(key)
                self.originals.pop(id(cached), None)
                cached = None
            view.append(cached or message)
        return view

    def begin(self, messages: Sequence[ModelMessage]) -> None:
        """Retain projections across turns, but release evidence removed by a checkpoint."""
        keys = {source_key(m) for m in messages}
        for key in list(self.replacements):
            if key not in keys:
                self.originals.pop(id(self.replacements.pop(key)), None)
                self.sources.pop(key, None)
        self.tried.clear()

    def restore(self, message: ModelMessage) -> ModelMessage:
        """Keep pre-projected protected results complete in the canonical history."""
        return self.originals.get(id(message), message)

    async def fit(self, messages: Sequence[ModelMessage], limit: int, *, reason: str, token) -> list[ModelMessage]:
        """Offload largest eligible outputs until the request fits or no useful reduction remains.

        Size is a capacity ordering, not an importance judgement. Readers and outputs whose
        reference would be larger than their body are kept intact. A failed fit remains explicit.
        """
        view = self.apply(messages)
        total = sum(message_tokens(m) for m in view)
        project = getattr(self.store, 'project_tool_output', None)
        if total <= limit or project is None:
            return view
        readers = {call.id for m in messages for call in m.tool_calls if _is_reader_call(call)}
        candidates = sorted((i for i, m in enumerate(view) if m.role == 'tool'
                             and m.tool_call_id not in readers and source_key(m) not in self.replacements), key=lambda i: message_tokens(view[i]), reverse=True)
        for index in candidates:
            if total <= limit:
                break
            message = view[index]
            key = source_key(message)
            if key in self.tried:
                continue
            self.tried.add(key)
            token.check()
            replacement = await project(message)
            if (replacement is None or replacement.role != 'tool' or replacement.tool_call_id != message.tool_call_id
                    or replacement.source_id != message.source_id):
                continue
            saved = message_tokens(message) - message_tokens(replacement)
            if saved <= 0:
                continue
            self.replacements[key] = replacement
            original = replace(message, tool_output_id=replacement.tool_output_id,
                               output_complete=replacement.output_complete)
            self.sources[key] = original
            self.originals[id(replacement)] = original
            view[index] = replacement
            total -= saved
            await self.store.emit('context.tool_output_projected', {
                'reason': reason, 'source_id': message.source_id, 'tool_call_id': message.tool_call_id,
                'tool_output_id': replacement.tool_output_id, 'saved_tokens': saved})
        return view

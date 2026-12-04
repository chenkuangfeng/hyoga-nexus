"""Context assembly for one Run (OpenSpec native-engine-split, 3.6).

Two steps keep the engine's existing order: `compact` runs before the turn.before transforms (which
may append messages), and `view` builds the model input after them. Definitions are frozen at Run
start: `freeze` records a digest and `ensure_frozen` refuses to continue if the tool schema changed,
so the prefix the provider caches is stable for the whole Run.
"""
from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass

from nexus_core.runtime import RuntimeFault

from .assembly import append_context
from .history import compact_history
from .budgeting import compression_threshold, effective_input_window
from .tokens import estimate_tokens as estimate_tokens
from .trajectory import CompactionTrace, changed_context_text
from .tool_history import tool_history_budget, trim_tool_history


def message_bytes(messages) -> int:
    """Count encoded payload bytes from content and tool-call arguments, one message at a time."""
    total = 0
    for message in messages:
        total += len(message.content.encode())
        for call in message.tool_calls:
            total += len(call.arguments.encode()) + len(call.name.encode())
    return total


def estimate_message_tokens(messages) -> int:
    """Estimate message payload plus per-message and per-tool-call protocol overhead."""
    total = 0
    for message in messages:
        total += estimate_tokens(message.content) + 4
        for call in message.tool_calls:
            total += estimate_tokens(call.arguments) + estimate_tokens(call.name) + 4
    return total


def _digest(definitions) -> str:
    return hashlib.sha256(str(definitions).encode()).hexdigest()


@dataclass(frozen=True)
class ModelView:
    """The messages sent this turn and the estimated token count used for the Run budget."""
    messages: list
    input_estimate: int


class ContextAssembler:
    """Owns compaction and the per-turn model view. Stateless between turns except the frozen digest."""

    def __init__(self, model, store, policy, *, compaction_model_factory=None):
        self.model, self.store, self.policy = model, store, policy
        self.compaction_model_factory = compaction_model_factory
        self._digest: str | None = None
        self._definitions_tokens = 0

    def freeze(self, definitions) -> None:
        """Record the tool schema for this Run. Call once, before the first turn."""
        self._digest = _digest(definitions)
        self._definitions_tokens = estimate_tokens(str(definitions))

    def ensure_frozen(self, definitions) -> None:
        """Fail explicitly if the tool schema differs from the one frozen at Run start."""
        if self._digest is None or _digest(definitions) != self._digest:
            raise RuntimeFault('context_prefix_changed')

    async def compact(self, history, *, token, budget, progress, force=False, turn=None):
        """Bound the history to the Run's context limit. Returns (history, removed_count)."""
        from nexus_runtimes.native.context.compaction import compact, compact_within
        input_window = effective_input_window(budget.max_context_tokens, budget.max_output_tokens)
        trigger = compression_threshold(budget.max_context_tokens, budget.max_output_tokens,
                                        self.policy.compact_high_ratio, self.policy.compact_threshold_tokens)
        # The ratio is an input-window target in Nexus, not Hermes' protected-tail ratio.
        target = max(1, min(int(input_window * self.policy.compact_low_ratio), int(trigger * 0.8)))
        if force:
            target = min(target, max(1, (estimate_message_tokens(history) + self._definitions_tokens) // 2))
        definition_tokens = self._definitions_tokens
        limit = max(1, input_window - definition_tokens)
        high = 0 if force else max(0, trigger - definition_tokens - 1)
        low = max(1, target - definition_tokens)
        # Judge pressure on the actual model view; count frozen definitions once, and trigger at >=.
        if not force:
            model_view = trim_tool_history(history, token_budget=tool_history_budget(input_window))
            if estimate_message_tokens(model_view) + definition_tokens < trigger:
                return history, 0
        before = estimate_message_tokens(trim_tool_history(history,
            token_budget=tool_history_budget(input_window))) + definition_tokens
        trace = CompactionTrace(self.store, progress, turn if turn is not None else progress.turns + 1,
            before, reason='provider_overflow' if force else 'threshold', trigger=trigger, target=target)
        await trace.start()
        try:
            if self.policy.summarize_context:
                compacted, removed = await compact(self.model, tuple(history), limit, token, budget, progress, self.store,
                    high=high, low=low, summary_max=self.policy.summary_max_chars,
                    summarizer_factory=self.compaction_model_factory, trace=trace)
            else:
                compacted, removed = compact_within(tuple(history), high, low, limit)
        except BaseException as exc:
            await trace.finish(before, 0, error='cancelled' if isinstance(exc, asyncio.CancelledError) else getattr(exc, 'code', 'context_compaction_failed'))
            raise
        after = estimate_message_tokens(trim_tool_history(compacted,
            token_budget=tool_history_budget(input_window))) + definition_tokens
        await trace.finish(after, removed, changed_context_text(history, compacted))
        if removed:
            history = list(compacted)
            await self.store.emit('context.compacted', {'omitted_messages': removed,
                'strategy': 'summary_or_archive' if self.policy.summarize_context else 'bounded_excerpts',
                'trigger_tokens': trigger, 'input_window_tokens': input_window, 'target_tokens': target})
        return history, removed

    def view(self, history, *, working, turn: int, definitions=None) -> ModelView:
        """Build this turn's model view after turn.before transforms have run.

        Pass the actual turn definitions when tools are withdrawn so the estimate matches the request.
        """
        messages = append_context(trim_tool_history(history),
                                  working.anchor(turn), tail=self.policy.working_memory_tail)
        definition_tokens = self._definitions_tokens if definitions is None else estimate_tokens(str(definitions))
        return ModelView(messages, estimate_message_tokens(messages) + definition_tokens)

    async def fit_request(self, messages, *, definitions, token_budget, progress, turn,
                          reason='input_budget', failure_code='budget_exhausted'):
        """Fit the sending view, recording reductions and failures without charging model usage."""
        before = estimate_message_tokens(messages) + estimate_tokens(str(definitions))
        trace = CompactionTrace(self.store, progress, turn, before, reason=reason, target=token_budget)
        started = before > token_budget
        if started:
            await trace.start()
        try:
            fitted, estimate, removed = self.fit_token_budget(messages, definitions=definitions,
                token_budget=token_budget, failure_code=failure_code)
        except BaseException as exc:
            if started:
                await trace.finish(before, 0, error='cancelled' if isinstance(exc, asyncio.CancelledError) else getattr(exc, 'code', 'context_compaction_failed'))
            raise
        if estimate < before:
            if not started:
                await trace.start()
            trace.strategy = 'tool_trim_and_excerpts'
        if started or estimate < before:
            await trace.finish(estimate, removed, changed_context_text(messages, fitted))
        return fitted, estimate, removed

    def fit_token_budget(self, messages, *, definitions, token_budget: int,
                         failure_code: str = 'budget_exhausted') -> tuple[list, int, int]:
        """Compact this model view to fit the current input allowance without changing stored history.

        Character compaction may not account for tool definitions and the assembled system prefix.
        This deterministic pass keeps the system message and newest complete user/tool exchange intact;
        older turns become labelled excerpts. It returns fitted messages, estimated input tokens and the
        number of omitted source messages. Old tool-result bodies are reduced against a soft
        input-derived budget first, so useful conversation is not discarded merely for tool output.
        """
        definition_tokens = estimate_tokens(str(definitions))
        candidate = trim_tool_history(messages, token_budget=tool_history_budget(token_budget - definition_tokens))
        removed = 0
        while True:
            estimate = estimate_message_tokens(candidate) + definition_tokens
            if estimate <= token_budget:
                return candidate, estimate, removed
            framing = 4 * len(candidate) + 4 * sum(len(message.tool_calls) for message in candidate)
            payload_tokens = token_budget - definition_tokens - framing
            if payload_tokens <= 0:
                raise RuntimeFault(failure_code, details={'reason': 'input_tokens', 'used': estimate, 'limit': max(0, token_budget)})
            try:
                compacted, omitted = compact_history(tuple(candidate), payload_tokens)
            except RuntimeFault:
                raise RuntimeFault(failure_code, details={'reason': 'input_tokens', 'used': estimate, 'limit': max(0, token_budget)}) from None
            if not omitted or len(compacted) >= len(candidate):
                raise RuntimeFault(failure_code, details={'reason': 'input_tokens', 'used': estimate, 'limit': max(0, token_budget)})
            candidate = list(compacted)
            removed += omitted

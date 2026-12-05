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
from .tool_history import hermes_tail_budget, trim_tool_history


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
        self.store.history_reader_enabled = any(d.name == 'read_conversation' for d in definitions)

    def ensure_frozen(self, definitions) -> None:
        """Fail explicitly if the tool schema differs from the one frozen at Run start."""
        if self._digest is None or _digest(definitions) != self._digest:
            raise RuntimeFault('context_prefix_changed')

    async def compact(self, history, *, token, budget, progress, force=False, turn=None):
        """Bound the history to the Run's context limit. Returns (history, removed_count)."""
        from nexus_runtimes.native.context.compaction import compact, compact_within
        input_window = effective_input_window(budget.max_context_tokens, budget.max_output_tokens, self.policy.compact_budget_version)
        trigger = compression_threshold(budget.max_context_tokens, budget.max_output_tokens,
                                        self.policy.compact_high_ratio, self.policy.compact_threshold_tokens, self.policy.compact_budget_version)
        # The ratio is an input-window target in Nexus, not Hermes' protected-tail ratio.
        target = max(1, min(int(input_window * self.policy.compact_low_ratio), int(trigger * 0.8)))
        if force:
            target = min(target, max(1, (estimate_message_tokens(history) + self._definitions_tokens) // 2))
        definition_tokens = self._definitions_tokens
        limit = max(1, input_window - definition_tokens)
        high = 0 if force else max(0, trigger - definition_tokens - 1)
        low = max(1, target - definition_tokens)
        # Hermes phase 1 runs under context pressure before paying for a model summary.
        before = estimate_message_tokens(history) + definition_tokens
        if not force and before < trigger:
            return history, 0
        tail_budget = hermes_tail_budget(budget.max_context_tokens, trigger)
        tool_after = before
        if any(m.role == 'tool' for m in history):
            tool_trace = CompactionTrace(self.store, progress, turn if turn is not None else progress.turns + 1,
                before, reason='provider_overflow' if force else 'threshold', trigger=trigger, target=tail_budget, phase='tool')
            await tool_trace.start()
            pruned = trim_tool_history(history, token_budget=tail_budget, input_window=input_window,
                                       context_window=budget.max_context_tokens)
            tool_after = estimate_message_tokens(pruned) + definition_tokens
            tool_trace.strategy = 'hermes_tool_prune'
            tool_trace.metadata['tool_results_changed'] = sum(a != b for a, b in zip(history, pruned) if a.role == 'tool')
            await tool_trace.finish(tool_after, 0, changed_context_text(history, pruned))
            history = pruned
        if not force and tool_after < trigger:
            return history, 0
        before = tool_after
        trace = CompactionTrace(self.store, progress, turn if turn is not None else progress.turns + 1,
            before, reason='provider_overflow' if force else 'threshold', trigger=trigger, target=target,
            phase='model' if self.policy.summarize_context else 'history')
        trace.metadata['definition_tokens'] = definition_tokens
        await trace.start()
        try:
            if self.policy.summarize_context:
                compacted, removed = await compact(self.model, tuple(history), limit, token, budget, progress, self.store,
                    high=high, low=low, summary_max=self.policy.summary_max_chars,
                    summarizer_factory=self.compaction_model_factory, trace=trace, policy=self.policy)
            else:
                compacted, removed = compact_within(tuple(history), high, low, limit)
        except BaseException as exc:
            await trace.finish(before, 0, error='cancelled' if isinstance(exc, asyncio.CancelledError) else getattr(exc, 'code', 'context_compaction_failed'))
            raise
        after = estimate_message_tokens(compacted) + definition_tokens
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
        messages = append_context(list(history),
                                  working.anchor(turn), tail=self.policy.working_memory_tail)
        definition_tokens = self._definitions_tokens if definitions is None else estimate_tokens(str(definitions))
        return ModelView(messages, estimate_message_tokens(messages) + definition_tokens)

    async def fit_request(self, messages, *, definitions, token_budget, progress, turn,
                          reason='input_budget', failure_code='budget_exhausted'):
        """Fit the sending view, recording reductions and failures without charging model usage."""
        before = estimate_message_tokens(messages) + estimate_tokens(str(definitions))
        if before <= token_budget:
            return list(messages), before, 0
        estimate = before
        pruned = list(messages)
        if any(m.role == 'tool' for m in messages):
            trace = CompactionTrace(self.store, progress, turn, before, reason=reason, target=token_budget, phase='tool')
            await trace.start()
            tail_budget = hermes_tail_budget(token_budget, token_budget)
            pruned = trim_tool_history(messages, token_budget=tail_budget, input_window=token_budget, context_window=token_budget)
            estimate = estimate_message_tokens(pruned) + estimate_tokens(str(definitions))
            trace.strategy = 'hermes_tool_prune'
            trace.metadata['tool_results_changed'] = sum(a != b for a, b in zip(messages, pruned) if a.role == 'tool')
            await trace.finish(estimate, 0, changed_context_text(messages, pruned))
            if estimate <= token_budget:
                return pruned, estimate, 0
        trace = CompactionTrace(self.store, progress, turn, estimate, reason=reason, target=token_budget, phase='history')
        await trace.start()
        try:
            fitted, estimate, removed = self.fit_token_budget(pruned, definitions=definitions,
                token_budget=token_budget, failure_code=failure_code, prune_tools=False)
        except BaseException as exc:
            await trace.finish(estimate, 0, error='cancelled' if isinstance(exc, asyncio.CancelledError) else getattr(exc, 'code', 'context_compaction_failed'))
            raise
        await trace.finish(estimate, removed, changed_context_text(pruned, fitted))
        return fitted, estimate, removed

    def fit_token_budget(self, messages, *, definitions, token_budget: int,
                         failure_code: str = 'budget_exhausted', prune_tools: bool = True) -> tuple[list, int, int]:
        """Compact this model view to fit the current input allowance without changing stored history.

        Character compaction may not account for tool definitions and the assembled system prefix.
        This deterministic pass keeps the system message and newest complete user/tool exchange intact;
        older turns become labelled excerpts. It returns fitted messages, estimated input tokens and the
        number of omitted source messages. Hermes Phase-1 tool pruning runs first under pressure;
        only the remaining oversized view proceeds to whole-history excerpts.
        """
        definition_tokens = estimate_tokens(str(definitions))
        candidate = list(messages)
        if prune_tools and estimate_message_tokens(candidate) + definition_tokens > token_budget:
            candidate = trim_tool_history(candidate, token_budget=hermes_tail_budget(token_budget, token_budget),
                input_window=token_budget, context_window=token_budget)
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

"""Canonical summary-first request planning after turn transforms and step providers.

Source history is distinct from request-local working/step contributions. Only ``prepare``
coordinates source reduction and wire rebuilding; final fitting validates without changing
evidence. Tool definitions stay frozen for the Run, and recovery state lives in progress.
"""
from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass, replace

from nexus_core.runtime import ModelMessage, RuntimeFault

from nexus_context.assembly import append_context
from nexus_context.budgeting import compression_threshold, effective_input_window, request_input_allowance
from nexus_context.tokens import estimate_message_tokens as estimate_message_tokens, estimate_tokens as estimate_tokens
from nexus_context.trajectory import CompactionTrace, changed_context_text
from nexus_runtimes.prompts import PUBLIC_PROGRESS_HINT


def message_bytes(messages) -> int:
    """Count encoded payload bytes from content and tool-call arguments, one message at a time."""
    total = 0
    for message in messages:
        total += len(message.content.encode())
        for call in message.tool_calls:
            total += len(call.arguments.encode()) + len(call.name.encode())
    return total


def _digest(definitions) -> str:
    return hashlib.sha256(str(definitions).encode()).hexdigest()


@dataclass(frozen=True)
class ModelView:
    """The messages sent this turn and the estimated token count used for the Run budget."""
    messages: list
    input_estimate: int


class ContextAssembler:
    """Own the frozen tool prefix and use durable progress for compaction recovery state."""

    def __init__(self, model, store, policy, *, compaction_model_factory=None, public_progress: bool = False):
        self.model, self.store, self.policy = model, store, policy
        self.compaction_model_factory = compaction_model_factory
        self.public_progress = public_progress
        from nexus_context.tool_projection import ToolProjection
        self._tool_projection = ToolProjection(store)
        self._digest: str | None = None
        self._definitions_tokens = 0

    def _tool_tokens(self, definitions):
        """Reuse the last schema estimate only while the full representation matches."""
        value = str(definitions)
        if getattr(self, '_last_schema', None) != value:
            self._last_schema = value
            self._last_tokens = estimate_tokens(value)
        return self._last_tokens

    def freeze(self, definitions) -> None:
        """Record the tool schema for this Run. Call once, before the first turn."""
        self._digest = _digest(definitions)
        self._definitions_tokens = self._tool_tokens(definitions)
        reader_enabled, reader_public = False, False
        for d in definitions:
            if d.name == 'read_conversation':
                reader_enabled = True
                break
            if d.name == 'history':
                props = d.parameters.get('properties', {}) if isinstance(d.parameters, dict) else {}
                actions = (props.get('action', {}).get('enum') or ()) if isinstance(props.get('action'), dict) else ()
                if 'read' in actions or 'session_id' in props:
                    reader_enabled, reader_public = True, True
                    break
        self.store.history_reader_enabled = reader_enabled
        self.store.history_reader_public = reader_public

    def ensure_frozen(self, definitions) -> None:
        """Fail explicitly if the tool schema differs from the one frozen at Run start."""
        if self._digest is None or _digest(definitions) != self._digest:
            raise RuntimeFault('context_prefix_changed')

    async def compact(self, history, *, token, budget, progress, force=False, turn=None,
                      overhead_tokens=0, definitions=None, input_limit=None, source_restore=None):
        """Publish one summary-first source projection, preserving originals on failure.

        ``overhead_tokens`` prices immutable working/step contributions without putting them
        into the historical summary. All thresholds and traces include the complete request.
        """
        from nexus_context.compaction import compact
        from nexus_context.planning import plan_exchanges
        definition_tokens = self._definitions_tokens if definitions is None else self._tool_tokens(definitions)
        input_window = effective_input_window(budget.max_context_tokens, budget.max_output_tokens)
        allowance = min(input_window, input_limit if input_limit is not None else input_window)
        trigger = min(allowance, compression_threshold(
            budget.max_context_tokens, budget.max_output_tokens, budget.compaction_threshold_percent))
        fixed = definition_tokens + overhead_tokens
        before = estimate_message_tokens(history) + fixed
        if not force and before < trigger:
            return history, 0
        target = max(1, min(int(input_window * .2), int(trigger * .8)))
        if force:
            target = min(target, max(1, before // 2))
        limit = allowance - fixed
        if limit <= 0:
            raise RuntimeFault('model_context_exceeded', details={'reason': 'fixed_context', 'used': fixed, 'limit': allowance})
        high = 0 if force else max(0, trigger - fixed - 1)
        low = max(1, target - fixed)
        # An indivisible fresh batch below the hard limit need not be summarized. Never
        # turn unread evidence into generic metadata merely to satisfy a soft target.
        plan = plan_exchanges(history, max(64, low // 2))
        summarizable = bool(plan.older) and (not hasattr(self.store, 'save_handoff') or any(m.source_id for m in plan.older))
        if not force and before <= allowance and not summarizable:
            return history, 0
        guard = progress.state.setdefault('context_compaction', {})
        rapid = (guard.get('rapid_refills', 0) + 1
                 if guard and progress.turns - guard.get('turn', -100) <= 2 else 0)
        if rapid >= 3:
            raise RuntimeFault('context_compaction_thrashing', details={
                'reason': 'rapid_refill', 'used': rapid, 'limit': 3,
                'input_tokens': before, 'last_after_tokens': guard.get('after', 0)})
        trace = CompactionTrace(self.store, progress, turn if turn is not None else progress.turns + 1,
            before, reason='provider_overflow' if force else 'threshold', trigger=trigger, target=target,
            phase='model')
        trace.metadata.update(definition_tokens=definition_tokens, request_overhead_tokens=overhead_tokens,
                              fixed_tokens=fixed)
        await trace.start()
        try:
            compacted, removed = await compact(self.model, tuple(history), limit, token, budget, progress, self.store,
                high=high, low=low, summarizer_factory=self.compaction_model_factory,
                trace=trace, policy=self.policy, strict=True, source_restore=source_restore)
        except BaseException as exc:
            await trace.finish(before, 0, error='cancelled' if isinstance(exc, asyncio.CancelledError) else getattr(exc, 'code', 'context_compaction_failed'))
            raise
        after = estimate_message_tokens(compacted) + fixed
        await trace.finish(after, removed, changed_context_text(history, compacted))
        if removed:
            history = list(compacted)
            progress.state['context_compaction'] = {'turn': progress.turns, 'after': after,
                                                    'rapid_refills': rapid}
            await self.store.save_progress(progress)
            await self.store.emit('context.compacted', {'omitted_messages': removed,
                'strategy': 'model_summary',
                'trigger_tokens': trigger, 'input_window_tokens': input_window, 'target_tokens': target})
        return history, removed

    async def prepare(self, history, *, working, turn, definitions, token, budget, progress,
                      extra_messages=(), force=False, system_hint=''):
        """Return the canonical source history and checked wire view for a single attempt.

        ``system_hint`` is host-authored guidance appended to the wire-only system message; it
        never enters the canonical history. The summary consumes Run tokens, so the input allowance
        is recomputed afterwards. Results that still exceed the complete input budget get recoverable
        wire projections; canonical evidence stays complete and reader results are never recursively
        externalized.
        """
        from nexus_context.planning import plan_exchanges
        projection = self._tool_projection
        original = tuple(history)
        projection.begin(history)
        view = self.view(history, working=working, turn=turn, definitions=definitions,
                         system_hint=system_hint)
        messages = [*view.messages, *extra_messages]
        overhead = max(0, estimate_message_tokens(messages) - estimate_message_tokens(history))
        fixed = self._tool_tokens(definitions) + overhead
        allowance, _ = request_input_allowance(budget, progress.tokens)
        # If even the minimal protected batch cannot fit, summarizing older exchanges
        # cannot help. Project that batch before paying to summarize the older prefix.
        plan = plan_exchanges(history, 64)
        protected = [history[0], *plan.recent] if history else []
        if estimate_message_tokens(projection.apply(protected)) + fixed > allowance:
            target = min(allowance, compression_threshold(
                budget.max_context_tokens, budget.max_output_tokens, budget.compaction_threshold_percent)) - fixed
            await projection.fit(protected, max(1, target), reason='protected_batch_exceeds_input', token=token)

        async def summarize():
            return await self.compact(projection.apply(history), token=token, budget=budget, progress=progress,
                force=force, turn=turn, overhead_tokens=overhead, definitions=definitions,
                input_limit=allowance, source_restore=projection.restore)

        try:
            history, removed = await summarize()
        except RuntimeFault as exc:
            # This rejection happens before a summary request: the protected batch leaves
            # no room for the checkpoint envelope. Make room once, then retry planning.
            if exc.code != 'protected_context_above_budget':
                raise
            before = len(projection.replacements)
            target = min(allowance, compression_threshold(
                budget.max_context_tokens, budget.max_output_tokens, budget.compaction_threshold_percent)) - fixed
            await projection.fit(protected, max(1, target), reason='protected_summary_envelope', token=token)
            if len(projection.replacements) == before:
                raise
            history, removed = await summarize()
        history = [projection.restore(m) for m in history]
        if tuple(history) != original:
            view = self.view(history, working=working, turn=turn, definitions=definitions, system_hint=system_hint)
            messages = [*view.messages, *extra_messages]
        messages = projection.apply(messages)
        allowance, remaining = request_input_allowance(budget, progress.tokens)
        messages = await projection.fit(messages, allowance - self._tool_tokens(definitions),
            reason='request_still_exceeds_input', token=token)
        failure = 'budget_exhausted' if remaining is not None else 'model_context_exceeded'
        messages, estimate, _ = await self.fit_request(messages, definitions=definitions,
            token_budget=allowance, failure_code=failure, progress=progress, turn=turn)
        return history, messages, estimate, remaining, removed

    def view(self, history, *, working, turn: int, definitions=None, system_hint: str = '') -> ModelView:
        """Build this turn's model view after turn.before transforms have run.

        Pass the actual turn definitions when tools are withdrawn so the estimate matches the request.
        ``system_hint`` is wire-only and appended after the existing system message, if any.
        """
        messages = list(history)
        if self.public_progress:
            # Project on the wire copy before budgeting. Canonical history, which
            # the compactor summarizes, never acquires this instruction.
            progress_section = f'## Progress updates\n{PUBLIC_PROGRESS_HINT}'
            if messages and messages[0].role == 'system':
                system = messages[0]
                base = system.content.rstrip()
                messages[0] = replace(system, content=f'{base}\n\n{progress_section}' if base else progress_section)
            else:
                messages.insert(0, ModelMessage('system', progress_section))
        if system_hint:
            if messages and messages[0].role == 'system':
                system = messages[0]
                base = system.content.rstrip()
                messages[0] = replace(system, content=f'{base}\n\n{system_hint}' if base else system_hint)
            else:
                messages.insert(0, ModelMessage('system', system_hint))
        messages = append_context(messages, working.anchor(turn), tail=self.policy.working_memory_tail)
        definition_tokens = self._definitions_tokens if definitions is None else self._tool_tokens(definitions)
        return ModelView(messages, estimate_message_tokens(messages) + definition_tokens)

    async def fit_request(self, messages, *, definitions, token_budget, progress, turn,
                          reason='input_budget', failure_code='budget_exhausted'):
        """Validate the exact sending view; reductions belong exclusively to ``prepare``."""
        try:
            return self.fit_token_budget(messages, definitions=definitions, token_budget=token_budget,
                                         failure_code=failure_code)
        except RuntimeFault as exc:
            before = estimate_message_tokens(messages) + self._tool_tokens(definitions)
            trace = CompactionTrace(self.store, progress, turn, before, reason=reason,
                                    target=token_budget, phase='history')
            trace.strategy = 'budget_validation'
            await trace.start()
            await trace.finish(before, 0, error=exc.code)
            raise

    def fit_token_budget(self, messages, *, definitions, token_budget: int,
                         failure_code: str = 'budget_exhausted', prune_tools: bool = True) -> tuple[list, int, int]:
        """Validate without modifying evidence; ``prune_tools`` is a compatibility-only argument."""
        estimate = estimate_message_tokens(messages) + self._tool_tokens(definitions)
        if estimate > token_budget:
            raise RuntimeFault(failure_code, details={'reason': 'input_tokens', 'used': estimate,
                                                      'limit': max(0, token_budget)})
        return list(messages), estimate, 0

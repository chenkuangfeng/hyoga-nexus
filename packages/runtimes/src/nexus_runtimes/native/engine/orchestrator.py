"""Single Native orchestrator; protocol, completion, context, hooks and tools are modules.

GA a9a36b4 loop/handler behavior and WeKnora e1f9a6166 response guards are translated
into async execution; platform code does not wrap this in a second model/tool loop.
"""
from __future__ import annotations
import asyncio
import time
from dataclasses import replace
from typing import Sequence
from nexus_core.runtime.errors import budget_fault
from nexus_core.native import HookContext, NativePolicy
from nexus_core.runtime import (
    LifecycleEvent, ModelMessage, RunContext, RunRequest, RuntimeCapabilities, RuntimeFault,
    RuntimeOutcome, RuntimeProgress, ToolDefinition,
)
from nexus_runtimes.native.context.diagnostics import RequestDiagnostics, elapsed
from nexus_runtimes.native.context import resolve_incomplete_exchanges
from nexus_runtimes.native.context.assembler import ContextAssembler
from nexus_runtimes.native.context.working import WorkingMemory, apply_checkpoint
from nexus_runtimes.native.hooks import HookRegistry
from .completion import CompletionJudge, JudgeDecision
from .turn import TurnExecutor, TurnResponse
from .dispatcher import ToolDispatcher


TOOL_REQUEST_CONTINUE = (
    'The tools you named are now available for this request: {tools}. '
    'Continue the task and call them as needed.'
)


def _trajectory_request_snapshot(messages: Sequence[ModelMessage],
                                 definitions: Sequence[ToolDefinition], *,
                                 max_context_tokens: int, diagnostics=None) -> dict[str, object]:
    """Capture the vendor-neutral request view for later authorized inspection.

    ``max_context_tokens`` is the effective window for this Run, so a reloaded session can show
    context usage without re-resolving model and agent limits on the client."""
    return {
        'diagnostics': diagnostics,
        'max_context_tokens': max_context_tokens,
        'messages': [{
            'role': message.role,
            'content': message.content,
            'tool_call_id': message.tool_call_id,
            'tool_calls': [{'id': call.id, 'name': call.name, 'arguments': call.arguments}
                           for call in message.tool_calls],
        } for message in messages],
        'tools': [{
            'name': tool.name,
            'description': tool.description,
            'parameters': tool.parameters,
            'side_effects': tool.side_effects,
            'requires_approval': tool.requires_approval,
        } for tool in definitions],
    }


def _trajectory_response_snapshot(response: TurnResponse) -> dict[str, object]:
    """Capture model text and structured calls without provider SDK objects."""
    return {
        'text': response.text,
        'first_token_ms': response.first_token_ms,
        'model_ms': response.model_ms,
        'input_tokens_total': response.input_tokens_total,
        'cache_read_reported': response.cache_read_reported,
        # Protocol-normalized total includes Anthropic cache input, while Chat/Responses
        # cache reads are already part of input. Do not reconstruct a bill from input+output.
        'total_tokens': response.tokens if response.usage else None,
        'finish_reason': response.finish_reason,
        'tool_calls': [{'id': call.id, 'name': call.name, 'arguments': call.arguments}
                       for call in response.calls],
    }


#: Sent on the last allowed turn, where tools are withdrawn so the model must answer (3.7).
FINAL_ANSWER_HINT = ('This is the last allowed turn and tools are disabled. '
                     'Give the final answer from the information already gathered.')
STEER_ACK_HINT = (
    'The user sent supplemental instructions while this task was running. '
    'Start your visible reply with one short sentence in the user\'s language confirming the key update. '
    'Then continue processing the task in this same response: make any tool calls still needed, '
    'or give the result if the task is ready. Do not stop after the acknowledgment alone.'
)


class AttemptCounter:
    """Run-scoped count of real model requests (3.15). Stored in progress.model_attempts.

    `begin_attempt` runs before each request, so a refused request is never sent. Retries count
    as separate attempts because each one is a billable provider call. When the Run uses a derived
    cap (``max_model_attempts == 0``), bounded rate-limit retries may grant limited extra attempts
    via ``allow_rate_limit_retry`` so transient 429s do not prematurely exhaust a healthy Run.
    """

    def __init__(self, progress: RuntimeProgress, store, limit: int, *, rate_limit_extra: int = 0):
        self.progress, self.store, self.limit = progress, store, limit
        self._rate_limit_extra = max(0, rate_limit_extra)
        self._rate_limit_granted = 0

    def allow_rate_limit_retry(self) -> None:
        """Grant one bounded extra attempt for a confirmed rate-limit retry or failover."""
        if self._rate_limit_granted < self._rate_limit_extra:
            self._rate_limit_granted += 1
            self.limit += 1

    async def begin_attempt(self) -> None:
        if self.progress.model_attempts >= self.limit:
            raise budget_fault('max_model_attempts', self.progress.model_attempts, self.limit)
        self.progress.model_attempts += 1
        await self.store.emit('model.attempt', {'attempt': self.progress.model_attempts, 'turn': self.progress.turns})


class RunOrchestrator:
    """Own one Run's lifecycle: budgets, cancellation, durable events and the turn loop (3.4).

    Model, context, completion and tool work are delegated to TurnExecutor, ContextAssembler,
    CompletionJudge and ToolDispatcher. One orchestrator serves exactly one Run; the worker builds
    a new instance per Run and never reuses it.
    

    Existing lifecycle callbacks remain supported. Typed context hooks may append context
    or done prompts, but neither hooks nor behavior settings alter registered tool grants.
    Progress state survives waiting_input resumes, including working memory and guards.
    """
    def __init__(self, model, tools, store, *, hooks=(), policy: NativePolicy | None = None,
                 transforms: HookRegistry | None = None, compaction_model_factory=None, context_providers=None,
                 public_progress: bool = False):
        self.model, self.tools, self.store = model, tools, store
        self.hooks, self.policy = list(hooks), policy or NativePolicy()
        self.transforms = transforms or HookRegistry()
        self.context_providers = context_providers
        # Builds the configured compaction model per summary call (P3); None means the Run's own model.
        self.compaction_model_factory = compaction_model_factory
        self.dispatcher = ToolDispatcher(tools, parallel=self.policy.parallel_reads,
                                         repeat_warn_at=self.policy.tool_repeat_warn_at,
                                         repeat_stop_at=self.policy.tool_repeat_stop_at,
                                         failure_stop_at=self.policy.tool_failure_stop_at)
        self.turn_executor = TurnExecutor(self.model, self.store, self.policy)
        self.context = ContextAssembler(self.model, self.store, self.policy,
                                        compaction_model_factory=compaction_model_factory,
                                        public_progress=public_progress)

    async def _hook(self, run_id, phase, turn=0, tool_name=None):
        for hook in tuple(self.hooks):
            try:
                async with asyncio.timeout(1):
                    await hook(LifecycleEvent(run_id, phase, turn, tool_name))
            except Exception:
                await self.store.emit('hook.failed', {'phase': phase, 'turn': turn})

    async def _transform(self, run_id, phase, turn, history, done):
        result = await self.transforms.trigger(HookContext(run_id, phase, turn, tuple(history)), self.store.emit)
        for message in result.append_messages:
            history.append(message); await self.store.message(message)
        done.extend(result.done_prompts)
        if len(done) > 20:
            raise RuntimeFault('hook_done_queue_exceeded')

    def capabilities(self) -> RuntimeCapabilities:
        """The Native backend supports every optional capability in the runtime contract."""
        return RuntimeCapabilities()

    async def run(self, request: RunRequest, context: RunContext) -> RuntimeOutcome:
        """Execute until a real answer, durable wait, explicit exit or bounded failure.

        All model calls remain within Run budgets. Pending tools are resolved without replay
        after a wait/exit. Cleanup occurs even for cancellation and unexpected adapter faults.
        """
        run_id, messages, budget = request.run_id, request.messages, request.budget
        token, progress = context.token, context.progress or RuntimeProgress()
        state = progress.state
        base_attempt_limit = budget.max_model_attempts or budget.max_rounds * (self.policy.model_retries + 1)
        rate_limit_extra = 0
        if budget.max_model_attempts == 0 and self.policy.model_retries > 0:
            rate_limit_extra = min(max(self.policy.rate_limit_retries, 1) * budget.max_rounds, 60)
            if int(state.get('rate_limit_deferrals', 0)) > 0:
                remaining_rounds = max(1, budget.max_rounds - progress.turns)
                resumed_floor = progress.model_attempts + remaining_rounds * (self.policy.model_retries + 1)
                base_attempt_limit = min(base_attempt_limit + 60, max(base_attempt_limit, resumed_floor))
        attempt_limit = base_attempt_limit
        bind_attempts = getattr(self.model, 'bind_attempts', None)
        if callable(bind_attempts):
            bind_attempts(AttemptCounter(progress, self.store, attempt_limit, rate_limit_extra=rate_limit_extra))
        bind_observer = getattr(self.model, 'bind_observer', None)
        if callable(bind_observer):
            async def _observe_model(kind: str, payload: dict) -> None:
                await self.store.emit(kind, {'turn': progress.turns, **payload})
            bind_observer(_observe_model)
        started, previous_seconds = time.monotonic(), progress.active_seconds
        diagnostics = RequestDiagnostics(self.store)
        history = list(messages) if state.get('pending_calls') else list(resolve_incomplete_exchanges(messages))
        if history and history[-1].role == 'user':
            state.pop('context_compaction', None)
            state.pop('tool_guard', None)  # resumed with the user's answer: earlier repeats no longer count
        judge = CompletionJudge(self.policy, state)
        working = WorkingMemory(state, self.policy)
        done = list(state.get('done_prompts', []))
        active_turn = 0
        outcome = RuntimeOutcome('failed', 'runtime_error')
        async def hook(phase, turn, name):
            await self._hook(run_id, phase, turn, name)
        async def append(message):
            identifier = await self.store.message(message)
            if identifier:
                message = replace(message, source_id=str(identifier))
            history.append(message)
        async def commit_group(events=(), message=None, progress=None):
            """Write adjacent observations in one store transaction when the store supports it (P7).

            Stores without `commit` fall back to the separate calls, so behavior is identical. Tool
            execution is never placed inside a group: its writes stay separate and short.
            """
            if hasattr(self.store, 'commit'):
                identifier = await self.store.commit(events=tuple(events), message=message, progress=progress)
            else:
                for kind, payload in events:
                    await self.store.emit(kind, payload)
                identifier = await self.store.message(message) if message is not None else None
                if progress is not None:
                    await self.store.save_progress(progress)
            if message is not None:
                history.append(replace(message, source_id=str(identifier)) if identifier else message)
            return identifier
        run_deadline = asyncio.timeout(max(0.001, budget.max_seconds - previous_seconds))
        try:
            async with run_deadline:
                # Tool definitions are fixed for the Run (P4). Execution-time authorization still
                # runs per call, so a revoked tool is refused even if it is still listed here.
                definitions = await self.tools.definitions()
                self.context.freeze(definitions)
                originals = getattr(self.tools, 'originals', None)
                offered_names = set(originals) if isinstance(originals, dict) else {d.name for d in definitions}
                working.can_ask_user = 'ask_user' in offered_names
                working.memory_enabled = (
                    bool(offered_names & {'memory', 'read_memory', 'search_memory'})
                    or any(m.role == 'system' and '## Memory' in m.content for m in history[:1])
                )
                if hasattr(self.store, 'freeze_context_tools'):
                    await self.store.freeze_context_tools(getattr(self.tools, 'frozen_catalog', definitions))
                await self._hook(run_id, 'agent.before')
                await self._transform(run_id, 'agent.before', progress.turns, history, done)
                if self.policy.project_name and not state.get('project_injected'):
                    await append(ModelMessage('user', '[PROJECT MODE: ' + self.policy.project_name + ']\n' + self.policy.project_context))
                    state['project_injected'] = True
                if state.get('pending_calls'):
                    from .recovery import resume_tools
                    resumed = await resume_tools(state, self.tools, token, definitions, hook, progress.turns, append,
                                                 progress=progress, budget=budget, working=working)
                    if state.pop('checkpoint_updated', False):
                        history = apply_checkpoint(history, working.key_info)
                        working.key_info = ''
                        working.history.clear()
                        state['key_info'] = ''
                        state['history_info'] = []
                    await self.store.save_progress(progress)
                    if resumed:
                        return resumed
                corrections: list[ModelMessage] = []
                while progress.turns < budget.max_rounds:
                    token.check()
                    if budget.max_tokens > 0 and progress.tokens >= budget.max_tokens:
                        raise budget_fault('max_tokens', progress.tokens, budget.max_tokens)
                    if progress.errors >= budget.max_errors:
                        raise budget_fault('max_errors', progress.errors, budget.max_errors)
                    # Steer is optional for standalone stores; production persists before returning it.
                    if hasattr(self.store, 'drain_steer'):
                        corrections.extend(await self.store.drain_steer())
                    if corrections:
                        history.extend(corrections)
                        # New user direction clears tool-loop counts (tool-call-hardening C).
                        state.pop('tool_guard', None)
                        state.pop('context_compaction', None)
                    progress.turns += 1
                    turn = active_turn = progress.turns
                    await self._hook(run_id, 'turn.before', turn)
                    await self._transform(run_id, 'turn.before', turn, history, done)
                    await self.store.emit('turn.started', {'turn': turn})
                    self.context.ensure_frozen(definitions)
                    # Last allowed turn: withdraw tools and say so; any call the model still makes is refused below.
                    last_turn = progress.turns >= budget.max_rounds
                    projection_start = time.perf_counter()
                    if hasattr(self.tools, 'select_turn'):
                        turn_definitions = await self.tools.select_turn(definitions, state, history)
                    else:
                        turn_definitions = self.tools.for_turn(definitions, state) if hasattr(self.tools, 'for_turn') else definitions
                    projection_ms = elapsed(projection_start)
                    turn_hint = '' if last_turn else getattr(self.tools, 'turn_hint', '')
                    if last_turn:
                        turn_definitions = ()
                    step_messages = ()
                    if self.context_providers is not None:
                        from nexus_core.runtime.context_assembly import RequestContextAssembler
                        cached = await self.store.load_context_blocks(lifetimes=('step',), step=turn)
                        blocks = await self.context_providers.collect(await self.store.context_build_input(turn),
                            self.store.emit, lifetimes=('step',), cached=cached)
                        if blocks:
                            extra = RequestContextAssembler().assemble(blocks, ())
                            await self.store.save_context_blocks(blocks, step=turn)
                            step_messages = extra.messages[1:]
                    if last_turn:
                        await self.store.emit('turn.tools_disabled', {'turn': turn})
                    extra_messages = (*step_messages,
                        *((ModelMessage('user', STEER_ACK_HINT),) if corrections else ()),
                        *((ModelMessage('user', FINAL_ANSWER_HINT),) if last_turn else ()))
                    corrections.clear()
                    assembly_start = time.perf_counter()
                    history, model_history, input_estimate, remaining_total, _ = await self.context.prepare(
                        history, working=working, turn=turn, definitions=turn_definitions,
                        token=token, budget=budget, progress=progress, extra_messages=extra_messages,
                        system_hint=turn_hint)
                    assembly_ms = elapsed(assembly_start)
                    request_input_estimate = input_estimate
                    remaining = remaining_total - input_estimate if remaining_total is not None else budget.max_output_tokens
                    await self.store.save_progress(progress)
                    await self._hook(run_id, 'model.before', turn)
                    trajectory_record_id = None
                    if hasattr(self.store, 'start_trajectory_record'):
                        trajectory_record_id = await self.store.start_trajectory_record(
                            turn, 1, input_estimate,
                            _trajectory_request_snapshot(model_history, turn_definitions,
                                diagnostics=diagnostics.measure(model_history, turn_definitions,
                                                                projection_ms, assembly_ms, extra_messages),
                                max_context_tokens=budget.max_context_tokens))
                    await self.store.emit('model.started', {'turn': turn,
                        'input_estimate_tokens': input_estimate,
                        'max_context_tokens': budget.max_context_tokens})
                    model_hook_active = True
                    deferred_outcome: RuntimeOutcome | None = None

                    async def _maybe_defer_rate_limit(exc: Exception) -> RuntimeOutcome | None:
                        """Suspend cleanly back to ``queued`` when durable deferral can outlast a long 429."""
                        if (not isinstance(exc, RuntimeFault) or exc.code != 'model_rate_limited'
                                or getattr(exc, 'output_started', False)):
                            return None
                        token.check()
                        if (not getattr(self.store, 'supports_rate_limit_deferral', False)
                                or self.policy.model_retries <= 0
                                or self.policy.rate_limit_max_deferrals <= 0):
                            return None
                        deferrals = int(state.get('rate_limit_deferrals', 0))
                        if deferrals >= self.policy.rate_limit_max_deferrals:
                            return None
                        vendor_wait = getattr(exc, 'retry_after', None)
                        if vendor_wait is not None:
                            if vendor_wait > self.policy.rate_limit_max_defer_seconds:
                                return None
                            defer_seconds = float(vendor_wait)
                        else:
                            defer_seconds = min(
                                float(self.policy.rate_limit_max_defer_seconds),
                                float(self.policy.rate_limit_defer_base_seconds) * (2 ** deferrals),
                            )
                        progress.turns = max(0, progress.turns - 1)
                        state['rate_limit_deferrals'] = deferrals + 1
                        await self.store.emit('run.rate_limit_deferred', {
                            'turn': turn,
                            'deferral': deferrals + 1,
                            'max_deferrals': self.policy.rate_limit_max_deferrals,
                            'delay_seconds': round(defer_seconds, 2),
                        })
                        return RuntimeOutcome(
                            'queued',
                            error_details={
                                'reason': 'model_rate_limited',
                                'used': deferrals + 1,
                                'limit': self.policy.rate_limit_max_deferrals,
                            },
                            defer_seconds=round(defer_seconds, 2),
                        )

                    try:
                        try:
                            response = await self.turn_executor.execute(model_history, turn_definitions, remaining, token, turn, budget)
                        except Exception as exc:
                            if trajectory_record_id is not None:
                                await self.store.finish_trajectory_record(trajectory_record_id, {}, {},
                                    progress.tokens, 'failed', getattr(exc, 'code', 'model_request_failed'))
                            deferred_outcome = await _maybe_defer_rate_limit(exc)
                            if deferred_outcome is not None:
                                return deferred_outcome
                            if not isinstance(exc, RuntimeFault) or exc.code != 'model_context_exceeded' or getattr(exc, 'output_started', False):
                                raise
                            # Provider context windows can be smaller than our configured estimate.
                            # Reuse the canonical planner once; never run a second lossy fitter.
                            await self._hook(run_id, 'model.after', turn)
                            model_hook_active = False
                            old_estimate = request_input_estimate
                            assembly_start = time.perf_counter()
                            history, retry_messages, retry_estimate, remaining_total, _ = await self.context.prepare(
                                history, working=working, turn=turn, definitions=turn_definitions,
                                token=token, budget=budget, progress=progress,
                                extra_messages=extra_messages, force=True, system_hint=turn_hint)
                            assembly_ms = elapsed(assembly_start)
                            request_input_estimate = retry_estimate
                            if retry_estimate >= old_estimate:
                                await self.store.emit('context.recovery_failed', {'turn': turn, 'reason': exc.code})
                                raise exc
                            if remaining_total is not None:
                                remaining = remaining_total - retry_estimate
                                if remaining <= 0:
                                    raise budget_fault('request_tokens', retry_estimate + 1, max(0, remaining_total))
                            else:
                                remaining = budget.max_output_tokens
                            await self.store.emit('model.recovery', {'turn': turn,
                                'reason': 'model_context_exceeded', 'action': 'compact_and_retry'})
                            await self._hook(run_id, 'model.before', turn)
                            model_hook_active = True
                            retry_record_id = None
                            if hasattr(self.store, 'start_trajectory_record'):
                                retry_record_id = await self.store.start_trajectory_record(
                                    turn, 2, retry_estimate,
                                    _trajectory_request_snapshot(retry_messages, turn_definitions,
                                        diagnostics=diagnostics.measure(retry_messages, turn_definitions,
                                                                        0, assembly_ms, extra_messages),
                                        max_context_tokens=budget.max_context_tokens))
                            await self.store.emit('model.started', {'turn': turn, 'recovery_attempt': 1,
                                'input_estimate_tokens': retry_estimate,
                                'max_context_tokens': budget.max_context_tokens})
                            try:
                                response = await self.turn_executor.execute(
                                    retry_messages, turn_definitions, remaining, token, turn, budget)
                            except Exception as retry_error:
                                if retry_record_id is not None:
                                    await self.store.finish_trajectory_record(retry_record_id, {}, {}, progress.tokens,
                                        'failed', getattr(retry_error, 'code', 'model_request_failed'))
                                deferred_outcome = await _maybe_defer_rate_limit(retry_error)
                                if deferred_outcome is not None:
                                    return deferred_outcome
                                raise
                            trajectory_record_id = retry_record_id
                    finally:
                        if model_hook_active:
                            await self._hook(run_id, 'model.after', turn)
                    if response.tokens:
                        progress.tokens += response.tokens
                    else:
                        from nexus_runtimes.native.context.assembler import estimate_tokens
                        progress.tokens += request_input_estimate + estimate_tokens(response.text + response.reasoning)
                        progress.tokens += sum(estimate_tokens(call.arguments) for call in response.calls)
                    if trajectory_record_id is not None:
                        await self.store.finish_trajectory_record(trajectory_record_id,
                            _trajectory_response_snapshot(response), response.usage, progress.tokens, 'completed')
                    completed = ('model.completed', {'turn': turn, 'tokens': progress.tokens,
                        'run_total_tokens': progress.tokens,
                        'request_input_estimate_tokens': request_input_estimate,
                        'max_context_tokens': budget.max_context_tokens,
                        'usage': response.usage})
                    if budget.max_tokens > 0 and progress.tokens > budget.max_tokens:
                        await self.store.emit(*completed)
                        raise budget_fault('max_tokens', progress.tokens, budget.max_tokens)
                    from nexus_runtimes.native.context.feedback import record_feedback
                    await record_feedback(self.store, progress, response.usage,
                        anthropic=getattr(self.store, 'usage_protocol', '') == 'anthropic_messages',
                        input_tokens_total=response.input_tokens_total, cache_read_reported=response.cache_read_reported)
                    if not response.calls or '<summary>' in response.text:
                        working.record(response.text)
                    # The completion event and the assistant message are adjacent writes (P7).
                    # `message.completed` carries the turn's whole text as a stored event: streamed `message.delta`
                    # text may live only on the live event bus, and the timeline of a finished Run is rebuilt
                    # from stored events (openspec 2026-11-07-run-event-streaming).
                    group = [completed]
                    if response.reasoning.strip():
                        group.append(('reasoning.completed', {'turn': turn, 'text': response.reasoning}))
                    if response.text:
                        group.append(('message.completed', {'turn': turn, 'text': response.text,
                                                           **({'interim': True} if response.calls else {})}))
                    await commit_group(events=group, message=ModelMessage('assistant', response.text, tuple(response.calls)))
                    terminal = False
                    granted_tools = (self.tools.request_tools(response.text, state)
                                     if hasattr(self.tools, 'request_tools') else ())
                    judgement = judge.judge(response.text, response.finish_reason, response.calls)
                    if judgement.decision == JudgeDecision.INCOMPLETE_TOOL_CALL:
                        for call in response.calls:
                            await append(ModelMessage('tool', 'Not executed: model truncated tool arguments.', tool_call_id=call.id))
                        await append(ModelMessage('user', 'Tool arguments were truncated. Use smaller valid tool calls; no operation was executed.'))
                        if judgement.error_code:
                            raise RuntimeFault(judgement.error_code)
                    elif judgement.decision == JudgeDecision.RETRY_EMPTY:
                        await append(ModelMessage('user', judgement.prompt))
                        await self.store.emit('model.recovery', {'turn': turn, 'reason': 'unusable_response'})
                    elif judgement.decision in (JudgeDecision.STALLED, JudgeDecision.FAIL):
                        raise RuntimeFault(judgement.error_code)
                    elif judgement.decision == JudgeDecision.CONTINUE_TRUNCATED:
                        await append(ModelMessage('user', judgement.prompt))
                        await self.store.emit('answer.continued', {'turn': turn, 'attempt': int(state.get('continuations', 0))})
                    elif judgement.decision in (JudgeDecision.ACCEPT, JudgeDecision.ACCEPT_TRUNCATED):
                        if granted_tools and not last_turn:
                            # The model named a requestable tool instead of answering; grant it and
                            # continue so the same Run can use it. The message is host context, not
                            # a new user request, so scene selection keeps the original query.
                            await append(ModelMessage('user',
                                TOOL_REQUEST_CONTINUE.format(tools=', '.join(f'`{n}`' for n in granted_tools)),
                                context_source='runtime:tool_request'))
                            await self.store.emit('turn.tools_requested', {'turn': turn, 'tools': list(granted_tools)})
                        elif done:
                            await append(ModelMessage('user', done.pop(0)))
                        else:
                            outcome, terminal = RuntimeOutcome('completed'), True
                            if judgement.decision == JudgeDecision.ACCEPT_TRUNCATED:
                                await self.store.emit('answer.truncated', {'turn': turn})
                    elif last_turn:
                        # Tools are withdrawn on the final turn; a call the model still makes is refused, never run.
                        for call in response.calls:
                            await append(ModelMessage('tool', 'Not executed: tools are disabled on the final turn.', tool_call_id=call.id))
                    else:
                        dispatch = await self.dispatcher.dispatch(response.calls, turn_definitions, token, hook, turn,
                            append=append, state=state, progress=progress, budget=budget, working=working)
                        if state.pop('checkpoint_updated', False):
                            history = apply_checkpoint(history, working.key_info)
                            working.key_info = ''
                            working.history.clear()
                            state['key_info'] = ''
                            state['history_info'] = []
                        if dispatch.terminal:
                            terminal, outcome = True, dispatch.outcome
                        elif dispatch.continuations:
                            await append(ModelMessage('user', '\n'.join(dispatch.continuations)))
                    await self._transform(run_id, 'turn.after', turn, history, done)
                    state['done_prompts'] = done
                    await commit_group(events=[('turn.completed', {'turn': turn})], progress=progress)
                    await self._hook(run_id, 'turn.after', turn)
                    active_turn = 0
                    # Late user corrections have priority over a natural final answer.
                    if terminal and outcome.status == 'completed' and hasattr(self.store, 'drain_steer'):
                        corrections = await self.store.drain_steer()
                        if corrections:
                            terminal = False
                    if terminal:
                        return outcome
                raise budget_fault('max_rounds', progress.turns, budget.max_rounds)
        except RuntimeFault as exc:
            if exc.code == 'budget_exhausted':
                await self.store.emit('budget.exhausted', {'turns': progress.turns, 'tokens': progress.tokens,
                    'errors': progress.errors, 'model_attempts': progress.model_attempts, **exc.details})
            return RuntimeOutcome('cancelled' if exc.code == 'cancelled' else 'interrupted' if exc.code == 'interrupted' else 'failed', exc.code, error_details=exc.details)
        except TimeoutError:
            if not run_deadline.expired():
                # A nested operation timed out; do not invent exhaustion of the Run duration.
                return RuntimeOutcome('failed', 'runtime_timeout')
            # This outer timeout bounds total active execution, distinct from one model request.
            details = {'reason': 'max_seconds', 'used': previous_seconds + time.monotonic() - started,
                       'limit': budget.max_seconds}
            await self.store.emit('budget.exhausted', {'turns': progress.turns, 'tokens': progress.tokens, **details})
            return RuntimeOutcome('failed', 'budget_exhausted', error_details=details)
        finally:
            progress.active_seconds = previous_seconds + time.monotonic() - started
            try:
                if active_turn:
                    await self._hook(run_id, 'turn.after', active_turn)
                await self.store.save_progress(progress)
                await self._hook(run_id, 'agent.after', progress.turns)
            finally:
                self.hooks.clear(); self.transforms.clear()
                try:
                    await self.model.close()
                except Exception:
                    await self.store.emit('resource.cleanup_failed', {'resource': 'model'})

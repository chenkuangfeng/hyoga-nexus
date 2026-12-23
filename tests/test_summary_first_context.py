"""Summary-first wire projections and authorized recovery of persisted public tool outputs."""
import asyncio
import json
import re
from uuid import UUID
from dataclasses import asdict, replace

import pytest
from sqlalchemy import select

from nexus_core.native import NativePolicy
from nexus_core.runtime import ExecutionBudget, ModelChunk, ModelMessage, RuntimeFault, RuntimeProgress, ToolCall, ToolResult
from nexus_platform.persistence.models import ContextSummaryRecord, MessageRecord, RunRecord, ToolOutputRecord
from nexus_platform.runs.service import create_run
from nexus_platform.memory.conversations import read_page
from nexus_runtimes.native.context.assembler import ContextAssembler
from nexus_runtimes.native.context.working import WorkingMemory
from nexus_runtimes.native.engine.cancellation import CancellationToken
from nexus_tools.builtins.tool_output import tool_output_tools
from nexus_worker.__main__ import run_once
from test_compaction_policy import Store
from test_compaction_recovery import durable_store
from test_native_runtime import FakeModel, call, registry, stack
from test_platform import database  # noqa: F401


class Summary:
    def __init__(self, *, failure=None, usage=50):
        self.requests = []
        self.failure, self.usage = failure, usage

    async def stream(self, request):
        self.requests.append(request)
        yield ModelChunk('usage', total_tokens=self.usage)
        if self.failure:
            raise RuntimeFault(self.failure)
        facts = list(dict.fromkeys(re.findall(r'FACT-\d+:\s*\d+', request.messages[-1].content)))
        yield ModelChunk('text', text='Goal: compare results. Important Information: ' + '; '.join(facts))
        yield ModelChunk('done', finish_reason='stop')

    async def close(self):
        pass


def source_history():
    history = [ModelMessage('system', 'rules'), ModelMessage('user', 'Compare three sources', source_id='goal')]
    for i in range(3):
        history.extend([ModelMessage('assistant', '', (ToolCall(f'c{i}', 'lookup', '{}'),), source_id=f'a{i}'),
                        ModelMessage('tool', 'x' * 700 + f'\nFACT-{i}: {10 + i}\n' + 'y' * 700,
                                     tool_call_id=f'c{i}', source_id=f't{i}')])
    return history


def assembler(model=None, store=None):
    policy = NativePolicy(working_memory=False)
    instance = ContextAssembler(model or Summary(), store or Store(), policy)
    instance.freeze(())
    return instance


def prepare(instance, history, progress=None, **kwargs):
    progress = progress or RuntimeProgress(turns=1)
    return asyncio.run(instance.prepare(history, working=WorkingMemory(progress.state, instance.policy),
        turn=progress.turns, definitions=(), token=CancellationToken(),
        budget=kwargs.pop('budget', ExecutionBudget(max_context_tokens=6000, max_output_tokens=600)),
        progress=progress, force=kwargs.pop('force', True), **kwargs))


def test_summary_reads_tool_facts_before_replacing_old_results():
    model, history = Summary(), source_history()
    original = list(history)
    current, wire, estimate, _, removed = prepare(assembler(model), history)
    assert removed > 0 and len(model.requests) == 1
    summary_input = model.requests[0].messages[-1].content
    assert 'FACT-0: 10' in summary_input and 'FACT-1: 11' in summary_input
    assert 'tool_call_id=c0' in summary_input and 'source_id=t0' in summary_input
    assert all(f'FACT-{i}: {10 + i}' in '\n'.join(m.content for m in wire) for i in range(3))
    assert history == original and wire == current and estimate < 5400
    assert wire[-1] == history[-1]  # unread result is still exact, with its owner
    assert any(c.id == 'c2' for m in wire for c in m.tool_calls)


def test_failed_summary_preserves_sources_and_cannot_publish_local_excerpts():
    model, store, history = Summary(failure='model_request_rejected'), Store(), source_history()
    progress = RuntimeProgress(turns=1)
    with pytest.raises(RuntimeFault, match='model_request_rejected'):
        prepare(assembler(model, store), history, progress)
    assert history == source_history() and store.summaries == []
    assert progress.tokens == 50
    assert not any(name == 'context.compacted' for name, _ in store.events)


def test_stale_checkpoint_candidate_is_not_installed():
    class Stale(Store):
        async def claim_compaction(self, scope, timeout): return {'allowed': True}
        async def save_handoff(self, *args): return False
        async def settle_compaction(self, ticket, error): self.error = error
    store, history = Stale(), source_history()
    with pytest.raises(RuntimeFault, match='summary_snapshot_stale'):
        prepare(assembler(store=store), history)
    assert store.error == 'summary_snapshot_stale' and store.summaries == []


def test_fit_only_validates_and_does_not_replace_tool_evidence():
    instance, history = assembler(), source_history()
    with pytest.raises(RuntimeFault, match='model_context_exceeded'):
        instance.fit_token_budget(history, definitions=(), token_budget=200, failure_code='model_context_exceeded')
    assert all(f'FACT-{i}' in history[3 + 2 * i].content for i in range(3))


def test_request_local_context_is_priced_but_never_added_to_summary_sources():
    model = Summary()
    extra = ModelMessage('user', 'STEP-PRIVATE-CONTEXT ' + 'z' * 900, context_source='step:reference')
    current, wire, estimate, _, _ = prepare(assembler(model), source_history(), extra_messages=(extra,))
    assert wire[-1] == extra and extra not in current
    assert 'STEP-PRIVATE-CONTEXT' not in model.requests[0].messages[-1].content
    assert estimate < 5400


def test_summary_usage_reduces_remaining_run_allowance_before_main_request():
    model = Summary(usage=1400)
    progress = RuntimeProgress(turns=1)
    with pytest.raises(RuntimeFault, match='budget_exhausted'):
        prepare(assembler(model), source_history(), progress,
                budget=ExecutionBudget(max_context_tokens=6000, max_output_tokens=600, max_tokens=1800))
    assert len(model.requests) == 1 and progress.tokens == 1400


def test_rapid_refills_stop_before_a_fourth_paid_summary_and_survive_serialization():
    model, progress = Summary(), RuntimeProgress(turns=1)
    instance = assembler(model)
    for turn in (1, 2, 3):
        progress.turns = turn
        prepare(instance, source_history(), progress)
        progress = RuntimeProgress(**json.loads(json.dumps(asdict(progress))))
    progress.turns = 4
    with pytest.raises(RuntimeFault, match='context_compaction_thrashing'):
        prepare(instance, source_history(), progress)
    assert len(model.requests) == 3


def test_single_unread_batch_under_hard_limit_is_not_pruned_for_soft_threshold():
    model = Summary()
    history = source_history()[:4]
    instance = assembler(model)
    instance.policy = instance.policy
    assert prepare(instance, history, force=False)[1] == history
    assert model.requests == []


def seed_spill(database, *, two=False):
    principal, tenant, session, run, grants = stack(database, ['echo', 'read_tool_output', 'read_conversation'],
        {'max_tokens': 100000, 'context_window_k': 2}, shared=True)
    tools = registry(lambda args, context: ToolResult('x' * 1500 + 'TAIL-FACT-' + args['text']))
    for item in tool_output_tools(): tools.register(item)
    calls = [call('echo', '{"text":"one"}', id='c1')]
    if two: calls.append(call('echo', '{"text":"two"}', id='c2'))
    model = FakeModel([calls, [ModelChunk('text', text='first answer')]])
    run_once(database, 'w', model_factory=lambda _: model, registry_factory=lambda _: tools)
    with database() as db:
        messages = list(db.scalars(select(MessageRecord).where(MessageRecord.run_id == run.id,
            MessageRecord.role == 'tool').order_by(MessageRecord.sequence)))
        # Recovery fixture: explicitly seed historical spill references. Small results now
        # remain inline in Native and must not rely on the former eager spill threshold.
        from nexus_core.platform import new_id, utc_now
        from nexus_platform.persistence.models import ToolInvocationRecord
        for message in messages:
            invocation = db.query(ToolInvocationRecord).filter_by(run_id=run.id,
                operation_id=message.runtime_metadata['tool_call_id']).one()
            output = ToolOutputRecord(id=new_id(), run_id=run.id, tenant_id=tenant.id,
                invocation_id=invocation.id, content=message.content, size_chars=len(message.content), created_at=utc_now())
            db.add(output)
            message.runtime_metadata = dict(message.runtime_metadata, tool_output_id=str(output.id), output_complete=True)
        db.commit()
    with database() as db:
        create_run(db, principal, tenant.id, session.id, message='Continue', idempotency_key='continue')
    return durable_store(database), messages, (principal, tenant, session, run, grants)


@pytest.mark.parametrize('legacy', [False, True])
def test_next_run_reads_old_output_by_authorized_message_id_with_paging(database, legacy):
    store, messages, _ = seed_spill(database)
    source = messages[0]
    if legacy:
        with database() as db, db.begin():
            row = db.get(MessageRecord, source.id)
            row.runtime_metadata = {k: v for k, v in row.runtime_metadata.items() if k != 'tool_output_id'}
    first = asyncio.run(store.read_conversation('current', 0, 0, 0, message_id=str(source.id)))
    second = asyncio.run(store.read_conversation('current', 0, 0, 0, 1000, message_id=str(source.id)))
    assert 'next_offset=1000' in first and 'TAIL-FACT-one' in second
    # The direct handle reader still cannot access another Run.
    assert asyncio.run(store.read_tool_output(source.runtime_metadata['tool_output_id'], 0)) is None


def test_message_reference_cannot_read_another_calls_output(database):
    store, messages, _ = seed_spill(database, two=True)
    with database() as db, db.begin():
        row = db.get(MessageRecord, messages[0].id)
        row.runtime_metadata = dict(row.runtime_metadata, tool_output_id=messages[1].runtime_metadata['tool_output_id'])
    result = asyncio.run(store.read_conversation('current', 0, 0, 0, 1000, message_id=str(messages[0].id)))
    assert 'TAIL-FACT-two' not in result


def test_history_output_reports_unsaved_tail(database):
    store, messages, _ = seed_spill(database)
    with database() as db, db.begin():
        row = db.get(ToolOutputRecord, UUID(messages[0].runtime_metadata['tool_output_id']))
        row.size_chars = len(row.content) + 1000
    result = asyncio.run(store.read_conversation('current', 0, 0, 0, 1000, message_id=str(messages[0].id)))
    assert 'output incomplete: missing tail was not saved' in result and 'TAIL-FACT-one' in result


def test_revoked_source_cannot_disclose_external_output(database):
    from nexus_platform.authz.resources import revoke_resource_grant
    store, messages, (principal, _, _, _, grants) = seed_spill(database)
    with database() as db:
        revoke_resource_grant(db, principal, grants[0].id)
    result = asyncio.run(store.read_conversation('current', 0, 0, 0, 1000, message_id=str(messages[0].id)))
    assert result == 'Conversation not found.'


def test_message_id_cannot_cross_session_boundary(database):
    store, messages, (_, tenant, session, _, _) = seed_spill(database)
    from uuid import uuid4
    with database() as db:
        assert read_page(db, tenant_id=tenant.id, owner_id=db.get(RunRecord, store.context.run_id).principal_id,
            current_session_id=session.id, session_id=uuid4(), around=0,
            allow_current=True, message_id=str(messages[0].id)) is None


def test_durable_multitool_answer_combines_three_sources_after_compaction(database):
    _, _, _, run, _ = stack(database, ['echo'], {'max_tokens': 100000, 'context_window_k': 2,
        'behavior': {'working_memory': False}})
    summary = Summary()
    async def answer():
        view = '\n'.join(m.content for m in main.requests[-1].messages)
        assert all(f'FACT-{i}: {10 + i}' in view for i in range(3))
        yield ModelChunk('text', text='Combined result: 10 + 11 + 12 = 33.')
        yield ModelChunk('done', finish_reason='stop')
    main = FakeModel([[call('echo', json.dumps({'text': str(i)}), id=f'lookup-{i}')] for i in range(3)] + [answer])
    tools = registry(lambda args, ctx: ToolResult('x' * 800 + f'\nFACT-{args["text"]}: {10 + int(args["text"])}\n' + 'y' * 800))
    run_once(database, 'w', model_factory=lambda _: main, registry_factory=lambda _: tools,
             compaction_model_factory=lambda: summary)
    with database() as db:
        row = db.get(RunRecord, run.id)
        assert row.status == 'completed', (row.error_code, row.error_details)
        assert db.scalar(select(ContextSummaryRecord).where(ContextSummaryRecord.source_run_id == run.id)) is not None
        originals = list(db.scalars(select(MessageRecord).where(MessageRecord.run_id == run.id, MessageRecord.role == 'tool')))
        assert len(originals) == 3 and all('x' * 800 in m.content for m in originals)
    assert len(main.requests) == 4 and summary.requests


def test_summary_without_protocol_completion_is_not_published():
    class Incomplete(Summary):
        async def stream(self, request):
            self.requests.append(request)
            yield ModelChunk('text', text='Only a partial handoff')
    model, store = Incomplete(), Store()
    with pytest.raises(RuntimeFault, match='summary_output_incomplete'):
        prepare(assembler(model, store), source_history())
    assert len(model.requests) == 2 and store.summaries == []


def test_approval_resume_keeps_structured_output_reference():
    from uuid import uuid4
    from nexus_runtimes.native.engine.recovery import resume_tools
    reference, appended = str(uuid4()), []
    class Gateway:
        async def execute(self, call, token):
            return ToolResult('preview', tool_output_id=reference, output_complete=False)
    state = {'pending_calls': [asdict(ToolCall('pending', 'lookup', '{}'))]}
    async def append(message): appended.append(message)
    async def hook(*args): pass
    result = asyncio.run(resume_tools(state, Gateway(), CancellationToken(), (), hook, 1, append,
        progress=RuntimeProgress(), budget=ExecutionBudget(), working=WorkingMemory(state, NativePolicy())))
    assert result is None and state['pending_calls'] == []
    assert appended[0].tool_output_id == reference and appended[0].output_complete is False


def test_read_conversation_message_id_schema_requires_a_valid_locator():
    from jsonschema import Draft202012Validator
    from nexus_tools.builtins.conversations import conversation_tools
    schema = next(t.definition.parameters for t in conversation_tools() if t.definition.name == 'read_conversation')
    validator = Draft202012Validator(schema)
    assert validator.is_valid({'session_id': 'current', 'message_id': '0' * 36})
    assert validator.is_valid({'session_id': 'current', 'sequence': 1})
    assert not validator.is_valid({'session_id': 'current'})


@pytest.mark.parametrize('finish', ['length', 'max_tokens', 'max_output_tokens', 'incomplete'])
def test_length_recovery_reduces_input_then_uses_actual_window_remainder(finish):
    from nexus_runtimes.native.context.compaction import compact
    from nexus_runtimes.native.context.assembler import estimate_message_tokens
    from nexus_runtimes.native.context.trajectory import CompactionTrace
    history = [ModelMessage('system', 'rules'), ModelMessage('user', 'Compare the verified numbers')]
    for i in range(8):
        history.extend([ModelMessage('assistant', '', (ToolCall(f'c{i}', 'lookup', '{}'),)),
                        ModelMessage('tool', '中' * 2100 + f' FACT-{i}: {i}', tool_call_id=f'c{i}')])
    history.append(ModelMessage('user', 'Continue with the combined answer'))
    store, progress = Store(), RuntimeProgress()
    requests = []
    class LengthThenComplete:
        async def stream(self, request):
            requests.append(request)
            assert estimate_message_tokens(request.messages) + request.max_output_tokens <= 10000
            if len(requests) == 1:
                yield ModelChunk('text', text='partial')
                yield ModelChunk('done', finish_reason=finish)
            else:
                yield ModelChunk('text', text='Goal retained. Earlier results compared; continue with latest request.')
                yield ModelChunk('done', finish_reason='stop')
    trace = CompactionTrace(store, progress, 1, estimate_message_tokens(history), reason='threshold', phase='model')
    result, removed = asyncio.run(compact(LengthThenComplete(), history, 8000, CancellationToken(),
        ExecutionBudget(max_context_tokens=10000, max_output_tokens=15000), progress, store,
        high=6800, low=1600, summary_max=15000, strict=True, trace=trace))
    assert removed > 0 and result[-1] == history[-1]
    assert len(requests) == 2
    assert requests[1].max_output_tokens > requests[0].max_output_tokens
    assert all(r.max_output_tokens == 10000 - 64 - estimate_message_tokens(r.messages) for r in requests)
    assert trace.metadata['summary_configured_output_tokens'] == 15000
    assert trace.metadata['summary_protocol_completed'] is True
    assert trace.metadata['summary_finish_reason'] == 'stop'
    assert 'summary_target_tokens' not in trace.metadata
    assert 'summary_output_floor_tokens' not in trace.metadata


def test_length_recovery_keeps_required_protocol_fallback_within_configured_cap():
    from nexus_runtimes.native.context.compaction import compact
    requests = []
    class Limited:
        async def stream(self, request):
            requests.append(request)
            yield ModelChunk('text', text='partial')
            yield ModelChunk('done', finish_reason='length')
    store = Store()
    with pytest.raises(RuntimeFault, match='summary_output_incomplete'):
        asyncio.run(compact(Limited(), source_history(), 8000, CancellationToken(),
            ExecutionBudget(max_context_tokens=10000, max_output_tokens=256), RuntimeProgress(), store,
            high=1000, low=500, summary_max=15000, strict=True))
    assert len(requests) == 2 and all(r.max_output_tokens <= 256 for r in requests)
    assert store.summaries == []


@pytest.mark.parametrize('target', [295, 591])
def test_old_short_target_inputs_use_window_remainder_without_numeric_target(target):
    from nexus_runtimes.native.context.compaction import compact
    from nexus_runtimes.native.context.summary_text import summary_source
    from nexus_runtimes.native.context.tokens import estimate_tokens
    from nexus_runtimes.native.context.trajectory import CompactionTrace
    source = [ModelMessage('user', ''), ModelMessage('assistant', 'a' * 3000)]
    # Build real source sizes that previously yielded 295/591; neither is a new target.
    low, high = 0, 5900
    while low < high:
        n = (low + high) // 2
        source[0] = replace(source[0], content='x' * n)
        if estimate_tokens(summary_source(source)) < target * 5:
            low = n + 1
        else:
            high = n
    source[0] = replace(source[0], content='x' * low)
    assert estimate_tokens(summary_source(source)) == target * 5
    history = [ModelMessage('system', 'rules'), *source, ModelMessage('user', 'Continue')]
    model, store, progress = Summary(), Store(), RuntimeProgress()
    trace = CompactionTrace(store, progress, 1, 7337, reason='threshold', phase='model')
    result, removed = asyncio.run(compact(model, history, 8000, CancellationToken(),
        ExecutionBudget(max_context_tokens=10000, max_output_tokens=15000), progress, store,
        high=100, low=1600, summary_max=15000, strict=True, trace=trace))
    assert removed == 2 and result[-1] == history[-1]
    assert 'summary_target_tokens' not in trace.metadata
    assert trace.metadata['summary_source_tokens'] == target * 5
    assert trace.metadata['partial_records'] == 0 and trace.metadata['omitted_records'] == 0
    assert model.requests[0].messages[-1].content == summary_source(source)
    from nexus_runtimes.native.context.assembler import estimate_message_tokens
    request = model.requests[0]
    assert request.max_output_tokens == 10000 - 64 - estimate_message_tokens(request.messages)
    assert 'Target approximately' not in request.messages[0].content
    assert 'summary_output_floor_tokens' not in trace.metadata


def test_length_recovery_reuses_independent_required_protocol_fallback():
    from nexus_runtimes.native.context.compaction import compact
    from nexus_runtimes.native.context.assembler import estimate_message_tokens
    requests = []
    class Recover:
        async def stream(self, request):
            requests.append(request)
            assert estimate_message_tokens(request.messages) + request.max_output_tokens <= 10000
            yield ModelChunk('text', text='Partial' if len(requests) == 1 else 'Goal retained; verified results below.')
            yield ModelChunk('done', finish_reason='length' if len(requests) == 1 else 'stop')
    asyncio.run(compact(Recover(), source_history(), 8000, CancellationToken(),
        ExecutionBudget(max_context_tokens=10000, max_output_tokens=15000), RuntimeProgress(), Store(),
        high=1000, low=1600, summary_max=15000, strict=True))
    assert requests[1].max_output_tokens > requests[0].max_output_tokens
    assert all(r.max_output_tokens == 10000 - 64 - estimate_message_tokens(r.messages) for r in requests)


@pytest.mark.parametrize('configured,model_cap', [(15000, 600), (300, 2000)])
def test_required_protocol_fallback_respects_configured_and_model_caps(configured, model_cap):
    from nexus_core.runtime.compaction import SummaryModelLimits
    from nexus_runtimes.native.context.compaction import compact
    model = Summary()
    model.summary_limits = SummaryModelLimits(context_tokens=10000, output_tokens=model_cap)
    asyncio.run(compact(model, source_history(), 8000, CancellationToken(),
        ExecutionBudget(max_context_tokens=10000, max_output_tokens=configured), RuntimeProgress(), Store(),
        high=1000, low=1600, strict=True))
    assert len(model.requests) == 1
    assert model.requests[0].max_output_tokens == min(configured, model_cap)


def test_required_protocol_fallback_uses_remaining_run_tokens_after_input():
    from nexus_runtimes.native.context.compaction import compact
    from nexus_runtimes.native.context.assembler import estimate_message_tokens
    model, progress = Summary(), RuntimeProgress(tokens=500)
    budget = ExecutionBudget(max_context_tokens=10000, max_output_tokens=15000, max_tokens=3000)
    asyncio.run(compact(model, source_history(), 8000, CancellationToken(), budget, progress, Store(),
        high=1000, low=1600, strict=True))
    request = model.requests[0]
    assert request.max_output_tokens == 2500 - estimate_message_tokens(request.messages)
    assert progress.tokens == 550


@pytest.mark.parametrize('characters', [500, 15000])
def test_summary_character_storage_limit_does_not_become_a_token_cap(characters):
    from nexus_runtimes.native.context.compaction import compact
    from nexus_runtimes.native.context.assembler import estimate_message_tokens
    model = Summary()
    asyncio.run(compact(model, source_history(), 8000, CancellationToken(),
        ExecutionBudget(max_context_tokens=10000, max_output_tokens=15000), RuntimeProgress(), Store(),
        high=1000, low=1600, summary_max=characters, strict=True))
    request = model.requests[0]
    assert request.max_output_tokens == 10000 - 64 - estimate_message_tokens(request.messages)
    assert request.max_output_tokens > characters // 3


@pytest.mark.parametrize('recover', [True, False])
@pytest.mark.parametrize('output_size', [2400, 4000])
def test_complete_oversized_summary_has_one_bounded_rewrite(recover, output_size):
    """Rejected complete outputs are billed but never replace the source checkpoint."""
    from nexus_runtimes.native.context.compaction import compact

    class Rewrite(Summary):
        async def stream(self, request):
            self.requests.append(request)
            yield ModelChunk('usage', total_tokens=50)
            text = 'z' * output_size
            if recover and len(self.requests) == 2:
                text = 'Goal: compare. FACT-0: 10; FACT-1: 11.'
            yield ModelChunk('text', text=text)
            yield ModelChunk('done', finish_reason='stop')

    model, store, history = Rewrite(), Store(), source_history()
    original, progress = list(history), RuntimeProgress(turns=1)
    operation = compact(model, history, 800, CancellationToken(),
        ExecutionBudget(max_context_tokens=6000, max_output_tokens=3000), progress, store,
        high=100, low=400, strict=True)
    if recover:
        result, removed = asyncio.run(operation)
        assert removed and 'FACT-0: 10' in result[1].content
        assert len(store.summaries) == 1
    else:
        with pytest.raises(RuntimeFault, match='summary_(above_budget|not_smaller)'):
            asyncio.run(operation)
        assert store.summaries == []
    assert len(model.requests) == 2 and progress.tokens == 100
    assert history == original
    assert model.requests[0].messages[-1].content == model.requests[1].messages[-1].content
    assert 'previous complete checkpoint' in model.requests[1].messages[0].content.lower()
    assert model.requests[1].max_output_tokens == 3000


def test_summary_reserves_host_recovery_notes_before_request():
    """A host-added recovery footer consumes acceptance space, not generation quota."""
    plain, recovery = Summary(), Summary()
    store = Store()
    instance = assembler(recovery, store)
    store.history_reader_enabled = True
    prepare(assembler(plain), source_history())
    prepare(instance, source_history())
    def room(model):
        return int(re.search(r'characters and (\d+) estimated tokens',
                             model.requests[0].messages[0].content).group(1))
    assert room(recovery) < room(plain)
    assert recovery.requests[0].max_output_tokens == plain.requests[0].max_output_tokens == 600
    assert 'history(action="read"' in store.summaries[0][0]


def test_summary_requests_provider_default_and_reports_only_required_protocol_fallback():
    from nexus_runtimes.native.context.compaction import compact
    from nexus_runtimes.native.context.trajectory import CompactionTrace
    from test_compaction_trajectory import RecordingStore
    model, store, progress = Summary(), RecordingStore(), RuntimeProgress()
    trace = CompactionTrace(store, progress, 1, 2000, reason='threshold', phase='model')
    asyncio.run(compact(model, source_history(), 8000, CancellationToken(),
        ExecutionBudget(max_context_tokens=10000, max_output_tokens=256), progress, store,
        high=1000, low=500, strict=True, trace=trace))
    assert model.requests[0].use_provider_output_default is True
    assert model.requests[0].max_output_tokens == 256  # required-protocol fallback only
    assert trace.metadata['summary_output_tokens'] is None
    assert trace.metadata['summary_required_output_fallback_tokens'] == 256
    assert trace.metadata['summary_output_policy'] == 'provider_default_or_required'
    child = next(row for row in store.records if row['purpose'] == 'context_summary')
    assert child['request']['max_output_tokens'] is None
    assert child['request']['required_output_token_fallback'] == 256
    assert child['request']['use_provider_output_default'] is True
    assert progress.tokens == 50

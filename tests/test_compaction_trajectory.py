"""Compaction operations and summary usage survive independently without double billing."""
import asyncio
from copy import deepcopy
from uuid import uuid4

import pytest

from nexus_core.native import NativePolicy
from nexus_core.runtime import ExecutionBudget, ModelChunk, ModelMessage, RuntimeFault, RuntimeProgress
from nexus_runtimes.native.context.assembler import ContextAssembler
from nexus_runtimes.native.engine.cancellation import CancellationToken
from test_context_budgeting import Store


class RecordingStore(Store):
    def __init__(self):
        super().__init__()
        self.records = []

    async def start_trajectory_record(self, turn, attempt, estimate, request, *, purpose='assistant'):
        row = {'id': str(len(self.records) + 1), 'purpose': purpose, 'request': deepcopy(request),
               'estimate': estimate, 'turn': turn, 'status': 'running'}
        self.records.append(row)
        return row['id']

    async def finish_trajectory_record(self, identifier, response, usage, total, status, error=None):
        row = next(r for r in self.records if r['id'] == identifier)
        row.update(response=deepcopy(response), usage=usage, total=total, status=status, error=error)


class SummaryModel:
    def __init__(self, store, failure=None, usage=66):
        self.store, self.failure, self.usage = store, failure, usage

    async def stream(self, request):
        assert [row['status'] for row in self.store.records] == ['running', 'running']
        if self.usage is not None:
            yield ModelChunk('usage', total_tokens=self.usage, usage={'input': 60, 'output': 6, 'cache_read': 20} if self.usage else {'input': 0, 'output': 0})
        if self.failure:
            raise RuntimeFault(self.failure)
        yield ModelChunk('text', text='Retained user goals and work.')
        yield ModelChunk('done', finish_reason='stop')


def run_compaction(*, old_size=39000, summarize=True, failure=None, absolute=0, usage=66, store=None, progress=None):
    store = store or RecordingStore()
    assembler = ContextAssembler(SummaryModel(store, failure, usage), store,
        NativePolicy(summarize_context=summarize, compact_threshold_tokens=absolute))
    assembler.freeze(())
    progress = progress or RuntimeProgress(tokens=100)
    history = [ModelMessage('system', 'instructions'), ModelMessage('user', 'x' * old_size),
               ModelMessage('assistant', 'old answer'), ModelMessage('user', 'current question')]
    result, removed = asyncio.run(assembler.compact(history, token=CancellationToken(),
        budget=ExecutionBudget(max_context_tokens=30000, max_output_tokens=15000), progress=progress))
    return store, result, progress


def test_summary_has_parent_trace_and_exact_usage_is_only_charged_once():
    store, result, progress = run_compaction()
    parent, summary = store.records
    assert parent['purpose'] == 'context_compaction' and parent['usage'] == {}
    info = parent['response']['compaction']
    assert info['reason'] == 'threshold' and info['trigger_tokens'] == 12750
    assert info['tokens_before'] > info['tokens_after']
    assert info['omitted_messages'] == 2 and info['strategy'] == 'model_summary'
    assert 'Retained user goals' in parent['response']['text']
    assert summary['purpose'] == 'context_summary'
    assert summary['request']['parent_record_id'] == parent['id']
    assert summary['request']['messages'][1]['content'].startswith('TURNS TO SUMMARIZE:\n[user]')
    assert summary['response']['total_tokens'] == 66
    assert summary['usage'] == {'input': 60, 'output': 6, 'cache_read': 20}
    assert parent['total'] == summary['total'] == progress.tokens == 166
    assert result[-1].content == 'current question'
    phase = [(name, payload) for name, payload in store.events if name.startswith('context.compaction.')]
    assert [name for name, _ in phase] == ['context.compaction.started', 'context.compaction.finished']
    assert phase[0][1]['operation_id'] == phase[1][1]['operation_id'] == parent['id']
    assert phase[1][1]['status'] == 'completed'
    assert all('text' not in payload for _, payload in phase)


@pytest.mark.parametrize('usage', [0, None])
def test_zero_actual_usage_and_missing_usage_remain_distinct(usage):
    store, _, progress = run_compaction(usage=usage)
    parent, summary = store.records
    assert summary['response']['total_tokens'] is usage
    assert parent['usage'] == {}
    if usage is None:
        assert summary['usage'] == {} and progress.tokens > 100
    else:
        assert progress.tokens == 100


@pytest.mark.parametrize('failure', ['model_request_rejected', 'cancelled'])
def test_failed_and_cancelled_summary_keeps_its_usage_and_trace(failure):
    store, progress = RecordingStore(), RuntimeProgress(tokens=100)
    with pytest.raises(RuntimeFault, match=failure):
        run_compaction(failure=failure, store=store, progress=progress)
    parent, summary = store.records
    assert summary['status'] == 'failed' and summary['error'] == failure
    assert summary['response']['total_tokens'] == 66 and progress.tokens == 166
    assert parent['status'] == 'failed' and parent['error'] == failure
    assert parent['response']['compaction']['phase'] == 'model'
    assert parent['response']['compaction']['strategy'] == 'model_summary'


@pytest.mark.parametrize('old_size,summarize,reason', [
    (39000, False, None),
])
def test_excerpt_only_operation_never_invents_model_usage(old_size, summarize, reason):
    store, result, progress = run_compaction(old_size=old_size, summarize=summarize)
    assert len(store.records) == 1
    parent = store.records[0]
    assert parent['response']['compaction']['degraded_reason'] == reason
    assert parent['usage'] == {} and progress.tokens == 100


def test_under_threshold_produces_no_phantom_operation():
    store, _, progress = run_compaction(old_size=3000)
    assert store.records == [] and progress.tokens == 100


def test_input_budget_fit_and_failed_fit_are_visible():
    store, progress = RecordingStore(), RuntimeProgress()
    assembler = ContextAssembler(None, store, NativePolicy())
    messages = [ModelMessage('system', 'instructions'), ModelMessage('user', 'x' * 10000),
                ModelMessage('assistant', 'previous answer'), ModelMessage('user', 'current question')]
    with pytest.raises(RuntimeFault):
        asyncio.run(assembler.fit_request(messages, definitions=(), token_budget=500,
            progress=progress, turn=2))
    assert store.records[0]['status'] == 'failed'
    assert store.records[0]['response']['compaction']['strategy'] == 'budget_validation'
    assert messages[1].content == 'x' * 10000
    with pytest.raises(RuntimeFault):
        asyncio.run(assembler.fit_request(messages[-1:], definitions=(), token_budget=1,
            progress=progress, turn=3, reason='provider_overflow'))
    assert store.records[1]['status'] == 'failed'
    assert store.records[1]['request']['compaction']['reason'] == 'provider_overflow'


from test_platform import database  # noqa: E402, F401
from test_native_runtime import FakeModel, stack  # noqa: E402
from nexus_worker.__main__ import run_once  # noqa: E402


def test_durable_records_use_existing_authorized_api_shape(database):
    from nexus_api.http.platform import trajectory_record_view
    from nexus_platform.errors import Forbidden, NotFound
    from nexus_platform.runs.service import create_run
    from nexus_platform.runs.trajectory import list_trajectory_records
    principal, tenant, session, _, _ = stack(database,
        budgets={'context_window_k': 4, 'behavior': {'summarize_context': True, 'compact_budget_version': 1}})
    run_once(database, 'worker', model_factory=lambda _: FakeModel([[ModelChunk('text', text='A' * 7000)]]))
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message='Second', idempotency_key='second')
    summary = FakeModel([[ModelChunk('text', text='short summary'),
                          ModelChunk('usage', total_tokens=66, usage={'input': 60, 'output': 6})]])
    run_once(database, 'worker', model_factory=lambda _: FakeModel([[ModelChunk('text', text='ok')]]),
        compaction_model_factory=lambda: summary)
    with database() as db:
        records = list_trajectory_records(db, principal, tenant.id, run.id)
        assert [r.purpose for r in records] == ['context_compaction', 'context_summary', 'assistant']
        views = [trajectory_record_view(r).model_dump(mode='json') for r in records]
        assert views[1]['request_snapshot']['parent_record_id'] == views[0]['id']
        assert views[1]['response_snapshot']['total_tokens'] == 66
        assert views[0]['usage'] == {}
    from nexus_platform.runs.events import list_events
    with database() as db:
        phase = [event for event in list_events(db, principal, tenant.id, run.id, after_sequence=0)
                 if event.event_type in ('context.compaction.started', 'context.compaction.phase', 'context.compaction.finished')]
        assert [event.event_type for event in phase] == ['context.compaction.started', 'context.compaction.finished']
        assert phase[0].payload['operation_id'] == phase[1].payload['operation_id'] == views[0]['id']
    with database() as db, pytest.raises((Forbidden, NotFound)):
        list_trajectory_records(db, principal, uuid4(), run.id)


def test_failed_fit_emits_matching_finished_event():
    store, progress = RecordingStore(), RuntimeProgress()
    assembler = ContextAssembler(None, store, NativePolicy())
    with pytest.raises(RuntimeFault):
        asyncio.run(assembler.fit_request([ModelMessage('user','protected request')], definitions=(),
            token_budget=1, progress=progress, turn=1))
    phase = [(name, payload) for name, payload in store.events if name.startswith('context.compaction.')]
    assert len(phase) == 2
    assert phase[0][1]['operation_id'] == phase[1][1]['operation_id']
    assert phase[1][1]['status'] == 'failed'


@pytest.mark.parametrize('case,expected', [
    ('growing', 'summary_not_smaller'), ('over_budget','summary_above_budget'),
    ('oversized_output','summary_output_too_large'), ('protected','protected_context_above_budget'),
])
def test_summary_rejection_has_specific_diagnostics_and_does_not_look_like_tool_failure(case,expected):
    from nexus_runtimes.native.context.compaction import compact
    from nexus_runtimes.native.context.assembler import estimate_message_tokens
    from nexus_runtimes.native.context.trajectory import CompactionTrace
    store, progress = RecordingStore(), RuntimeProgress()
    old = 'old ' * (100 if case == 'growing' else 9750)
    recent = 'r' * (39000 if case == 'protected' else 36000 if case == 'over_budget' else 10)
    messages = [ModelMessage('system','rules'),ModelMessage('user',old),
                ModelMessage('assistant','old answer'),ModelMessage('user',recent)]
    high = 100 if case == 'growing' else 12749
    text = 's' * (1000 if case == 'growing' else 9000 if case == 'oversized_output' else 3000)
    trace = CompactionTrace(store,progress,1,estimate_message_tokens(messages),reason='threshold',phase='model')
    class Model:
        async def stream(self, request):
            yield ModelChunk('usage',total_tokens=66,usage={'input':60,'output':6})
            yield ModelChunk('text',text=text)
            yield ModelChunk('done',finish_reason='stop')
    async def execute():
        await trace.start()
        result, removed = await compact(Model(),messages,15000,CancellationToken(),
            ExecutionBudget(max_context_tokens=30000,max_output_tokens=15000),progress,store,
            high=high,low=80 if case == 'growing' else 3000,trace=trace)
        await trace.finish(estimate_message_tokens(result),removed)
    asyncio.run(execute())
    info = store.records[0]['response']['compaction']
    assert info['phase'] == 'history' and info['degraded_reason'] == expected
    assert isinstance(info['protected_tokens'],int) and isinstance(info['summary_acceptance_tokens'],int)
    if case == 'protected':
        assert len(store.records) == 1 and info['model_called'] is False and progress.tokens == 0
    else:
        assert len(store.records) == (3 if case == 'oversized_output' else 2)
        assert progress.tokens == (132 if case == 'oversized_output' else 66)
        child = store.records[1]
        assert child['response']['discard_reason'] == expected
        assert child['response']['accepted'] is False
        if case != 'oversized_output':
            assert child['status'] == 'completed' and child['error'] is None
            assert isinstance(info['summary_result_tokens'],int)


def test_oversized_history_is_bounded_before_summary_request():
    store, result, progress = run_compaction(old_size=100000)
    assert len(store.records) == 2
    assert store.records[1]['response']['accepted'] is True
    assert progress.tokens == 166
    assert result[-1].content == 'current question'

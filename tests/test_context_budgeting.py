"""Compaction and generation share a finite window, including equal input/output settings."""
import asyncio

import pytest

from nexus_core.native import NativePolicy
from nexus_core.runtime import ExecutionBudget, ModelChunk, ModelMessage, RuntimeFault, RuntimeProgress
from nexus_platform.runs import settings
from nexus_runtimes.native.context.assembler import ContextAssembler, estimate_message_tokens
from nexus_runtimes.native.context.budgeting import compression_threshold, request_input_allowance
from nexus_runtimes.native.engine.cancellation import CancellationToken
from nexus_runtimes.native.engine.turn import TurnExecutor


@pytest.mark.parametrize('window,output,ratio,absolute,expected', [
    (30000, 15000, .5, 0, 12750),
    (128000, 8000, .5, 0, 90000),
    (512000, 8000, .5, 0, 252000),
    (30000, 30000, .5, 0, 25500),
    (30000, 15000, .5, 10000, 10000),
    (30000, 15000, 1, 0, 12750),
])
def test_reference_thresholds(window, output, ratio, absolute, expected):
    assert compression_threshold(window, output, ratio, absolute) == expected


def test_equal_output_window_can_fit_input_and_cumulative_budget_still_applies():
    budget = ExecutionBudget(max_context_tokens=30000, max_output_tokens=30000)
    allowance, remaining = request_input_allowance(budget, 0)
    assert allowance == 29935 and remaining is None
    budget.max_tokens = 100000
    allowance, remaining = request_input_allowance(budget, 1000)
    assert allowance == 29935 and remaining == 99000
    with pytest.raises(RuntimeFault) as exc:
        request_input_allowance(budget, 99999)
    assert exc.value.code == 'budget_exhausted'


class Store:
    def __init__(self):
        self.events = []

    async def emit(self, name, payload):
        self.events.append((name, payload))

    async def save_progress(self, progress):
        pass


class Model:
    def __init__(self):
        self.requests = []

    async def stream(self, request):
        self.requests.append(request)
        yield ModelChunk('text', text='Historical work summarized.')
        yield ModelChunk('done', finish_reason='stop')


def test_actual_request_reduces_generation_cap_when_output_equals_window():
    model, store = Model(), Store()
    budget = ExecutionBudget(max_context_tokens=30000, max_output_tokens=30000)
    messages = [ModelMessage('user', 'x' * 45000)]
    executor = TurnExecutor(model, store, NativePolicy())
    asyncio.run(executor.execute(messages, (), 30000, CancellationToken(), 1, budget))
    assert 0 < model.requests[0].max_output_tokens < 15000
    assert estimate_message_tokens(messages) + model.requests[0].max_output_tokens <= 30000 - 64


@pytest.mark.parametrize('old_size,expected_calls', [(36000, 0), (39000, 1), (100000, 0)])
def test_summary_triggers_at_reserved_input_threshold_and_bounds_its_own_request(old_size, expected_calls):
    model, store = Model(), Store()
    assembler = ContextAssembler(model, store, NativePolicy())
    assembler.freeze(())
    history = [ModelMessage('system', 'instructions'), ModelMessage('user', 'x' * old_size),
               ModelMessage('assistant', 'old answer'), ModelMessage('user', 'current question')]
    result, removed = asyncio.run(assembler.compact(history, token=CancellationToken(),
        budget=ExecutionBudget(max_context_tokens=30000, max_output_tokens=15000), progress=RuntimeProgress()))
    assert len(model.requests) == expected_calls
    assert history[1].content == 'x' * old_size
    assert result[-1].content == 'current question'
    if old_size >= 39000:
        assert removed > 0
        assert estimate_message_tokens(result) < 12750
        assert any(name == 'context.compacted' and payload['trigger_tokens'] == 12750
                   for name, payload in store.events)


def test_old_explicit_values_are_preserved_and_partial_old_configuration_remains_valid():
    old = {'budgets': {}, 'behavior': {'compact_high_ratio': 1.0, 'compact_low_ratio': .6}}
    merged = settings.validate(old)
    assert merged['behavior']['compact_high_ratio'] == 1.0
    assert merged['behavior']['compact_low_ratio'] == .6
    assert merged['behavior']['compact_threshold_tokens'] == 0
    assert settings.validate({'budgets': {}, 'behavior': {'compact_low_ratio': .6}})
    assert 'compact_threshold_tokens' not in old['behavior']

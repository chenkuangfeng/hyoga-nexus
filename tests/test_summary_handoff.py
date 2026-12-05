"""Summary handoff quality and budget regressions against local Hermes behavior."""
import asyncio

import pytest

from nexus_core.runtime import ModelChunk, ModelMessage, RuntimeProgress, ToolCall
from nexus_core.runtime.budgets import ExecutionBudget
from nexus_runtimes.native.context.compaction import compact
from nexus_runtimes.native.context.summary_text import (
    SUMMARY_PREFIX, bounded, clean, fallback_handoff, summary_source,
)
from nexus_runtimes.native.context.tokens import estimate_tokens
from test_compaction_policy import Store, _Token


def test_tool_evidence_and_redaction_survive_serialization_without_mutating_source():
    call = ToolCall('c1', 'exec_command', '{"cmd":"pytest tests/test_api.py", "api_key":"private-value"}')
    messages = [ModelMessage('assistant', '<think>scratch</think>Running tests', tool_calls=(call,)),
                ModelMessage('tool', 'exit code 0: 12 passed', tool_call_id='c1')]
    text = summary_source(messages)
    assert 'exec_command' in text and 'pytest tests/test_api.py' in text
    assert 'tool_call_id=c1' in text and '12 passed' in text
    assert 'private-value' not in text and 'scratch' not in text
    assert 'private-value' in call.arguments


def test_bounded_input_preserves_prior_handoff_and_labels_omissions():
    messages = [ModelMessage('user', SUMMARY_PREFIX + 'EARLY FACT: blue deployment',
                             context_source='runtime:compaction_summary'),
                ModelMessage('user', '开始' * 10000 + '结束')]
    text = summary_source(messages, 220)
    assert estimate_tokens(text) <= 220
    assert 'EARLY FACT' in text and 'NEW TURNS TO INCORPORATE' in text
    assert 'omitted' in text and '结束' in text


def test_structured_fallback_preserves_goals_paths_errors_and_uncertainty():
    messages = [ModelMessage('user', SUMMARY_PREFIX + 'EARLY FACT', context_source='runtime:compaction_summary'),
                ModelMessage('user', 'Fix /project/app/main.py; keep API compatible'),
                ModelMessage('assistant', '', tool_calls=(ToolCall('c1', 'exec_command', '{"cmd":"pytest"}'),)),
                ModelMessage('tool', 'FAILED: timeout', tool_call_id='c1')]
    text = fallback_handoff(messages, 1200)
    assert estimate_tokens(text) <= 1200
    for value in ('EARLY FACT', 'keep API compatible', '/project/app/main.py', 'exec_command', 'timeout',
                  'not independently verified', 'Previous Summary Snapshot'):
        assert value in text


@pytest.mark.parametrize('reply', ['s' * 4000, '摘要内容' * 1000])
def test_small_window_large_output_accepts_complete_summary_above_old_character_guard(reply):
    class Model:
        async def stream(self, request):
            self.request = request
            yield ModelChunk('text', text=reply)
            yield ModelChunk('done', finish_reason='stop')
    model, store = Model(), Store()
    messages = [ModelMessage('system', 'rules'), ModelMessage('user', 'old ' * 12000, source_id='m1'),
                ModelMessage('assistant', 'old answer', source_id='m2'), ModelMessage('user', 'current')]
    result, removed = asyncio.run(compact(model, messages, 10000, _Token(),
        ExecutionBudget(max_context_tokens=10000, max_output_tokens=15000), RuntimeProgress(), store,
        high=8500, low=2000))
    assert removed == 2 and len(store.summaries) == 1
    assert result[-1] == messages[-1]
    request = model.request
    prompt, archive = (m.content for m in request.messages)
    assert 'Target approximately' not in prompt
    assert 'concise handoff' in prompt
    assert estimate_tokens(prompt) + estimate_tokens(archive) + 8 + request.max_output_tokens + 64 <= 10000
    assert request.max_output_tokens < 15000
    assert store.events == []


def test_secret_redaction_happens_before_head_tail_cut():
    text = '-----BEGIN PRIVATE KEY-----\n' + 'x' * 10000 + '\n-----END PRIVATE KEY-----'
    assert bounded(clean(text), 30) == '[REDACTED]'


@pytest.mark.parametrize('window', [2000, 4000])
def test_small_window_reserves_both_input_and_summary_output(window):
    class Model:
        async def stream(self, request):
            self.request = request
            yield ModelChunk('text', text='api_key=private-value; verified tests passed')
            yield ModelChunk('done', finish_reason='stop')
    model, store = Model(), Store()
    messages = [ModelMessage('system', 'rules'), ModelMessage('user', 'history ' * 6000, source_id='m1'),
                ModelMessage('assistant', 'old answer', source_id='m2'), ModelMessage('user', 'current')]
    result, _ = asyncio.run(compact(model, messages, window, _Token(),
        ExecutionBudget(max_context_tokens=window, max_output_tokens=15000), RuntimeProgress(), store,
        high=int(window * .85), low=window // 5))
    assert len(store.summaries) == 1
    assert 'private-value' not in store.summaries[0][0]
    assert 'verified tests passed' in result[1].content
    assert model.request.max_output_tokens > 0

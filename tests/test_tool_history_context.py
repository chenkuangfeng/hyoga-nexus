"""Hermes text Phase-1: deterministic summaries, content-only dedup and pressure escapes."""
import asyncio
from dataclasses import replace

import pytest

from nexus_core.native import NativePolicy
from nexus_core.runtime import ExecutionBudget, ModelMessage, RuntimeProgress, RuntimeFault, ToolCall
from nexus_runtimes.native.context.assembler import ContextAssembler, estimate_message_tokens
from nexus_runtimes.native.context.tool_history import hermes_tail_budget, trim_tool_history
from nexus_runtimes.native.context.tool_summaries import _summarize_tool_result
from test_compaction_trajectory import RecordingStore, SummaryModel
from nexus_runtimes.native.engine.cancellation import CancellationToken


def exchange(identifier, content, *, name='read', arguments='{}'):
    return [ModelMessage('assistant', '', (ToolCall(identifier, name, arguments),)),
            ModelMessage('tool', content, tool_call_id=identifier, source_id='source-' + identifier)]


def test_old_body_becomes_hermes_one_line_summary_without_rewriting_metadata():
    history = [ModelMessage('user', 'task'), *exchange('old', 'long result ' * 1000), *exchange('new', 'latest')]
    result = trim_tool_history(history, token_budget=500)
    assert result[2].content == '[read] (12,000 chars result)'
    assert replace(result[2], content=history[2].content) == history[2]
    assert result[-2:] == history[-2:]
    assert estimate_message_tokens(result) < estimate_message_tokens(history) // 2


def test_short_results_and_existing_stubs_are_not_expanded():
    history = [*exchange('old', 'not found'), *exchange('new', 'ok')]
    assert trim_tool_history(history, token_budget=1) == history
    history = [*exchange('old', '[read] (10,000 chars result)'), *exchange('new', 'ok')]
    assert trim_tool_history(history, token_budget=1) == history


def test_pressure_can_reclaim_older_results_inside_recent_tail_and_is_idempotent():
    history = [*exchange('old', 'A' * 9000), *exchange('middle', 'B' * 9000), *exchange('new', 'new result')]
    result = trim_tool_history(history, token_budget=1000)
    assert all('chars result)' in result[i].content for i in (1, 3))
    assert result[-2:] == history[-2:]
    assert trim_tool_history(result, token_budget=1000) == result


@pytest.mark.parametrize('name,arguments', [('read', '{}'), ('other', '{"different":true}')])
def test_hermes_dedup_keys_on_content_alone_and_keeps_latest(name, arguments):
    body = 'same result\n' * 200
    history = [*exchange('old', body), *exchange('new', body, name=name, arguments=arguments)]
    result = trim_tool_history(history)
    assert result[1].content == '[Duplicate tool output — same content as a more recent call]'
    assert result[-1].content == body
    assert [m.tool_call_id for m in result] == [m.tool_call_id for m in history]


def test_parallel_unread_round_is_spared_when_within_twenty_percent_input():
    history = [ModelMessage('system', 'rules'), ModelMessage('user', 'task'),
               *exchange('old', 'A' * 5000),
               ModelMessage('assistant', '', (ToolCall('a', 'read', '{}'), ToolCall('b', 'read', '{}'))),
               ModelMessage('tool', 'B' * 600, tool_call_id='b'),
               ModelMessage('tool', 'C' * 600, tool_call_id='a')]
    result = trim_tool_history(history, token_budget=100, input_window=5000, context_window=6000)
    assert result[-3:] == history[-3:]
    assert result[3].content == '[read] (5,000 chars result)'


def test_oversized_latest_round_is_not_unconditionally_protected():
    history = [ModelMessage('system', 'rules'), ModelMessage('user', 'task'), *exchange('new', 'N' * 30000)]
    result = trim_tool_history(history, token_budget=500, input_window=10000, context_window=15000)
    assert result[-1].content == '[read] (30,000 chars result)'
    assert result[-2].tool_calls == history[-2].tool_calls
    assembler = ContextAssembler(None, None, NativePolicy())
    with pytest.raises(RuntimeFault):
        assembler.fit_token_budget(history, definitions=(), token_budget=500)


def test_ambiguous_and_orphan_pairs_remain_intact():
    history = [*exchange('dup', 'D' * 4000), *exchange('dup', 'D' * 4000),
               ModelMessage('tool', 'E' * 4000, tool_call_id='unknown'), *exchange('new', 'ok')]
    assert trim_tool_history(history, token_budget=1) == history


def test_tool_sources_reach_paid_summary_without_generic_pruning():
    store = RecordingStore()
    assembler = ContextAssembler(SummaryModel(store), store, NativePolicy())
    assembler.freeze(())
    history = [ModelMessage('system', 'rules'), ModelMessage('user', 'task'),
               *exchange('old', 'A' * 20000), *exchange('new', 'latest')]
    result, omitted = asyncio.run(assembler.compact(history, token=CancellationToken(),
        budget=ExecutionBudget(max_context_tokens=2000, max_output_tokens=500), progress=RuntimeProgress()))
    assert result != history and omitted > 0
    assert len(store.records) == 2 and store.records[0]['purpose'] == 'context_compaction'
    assert store.records[0]['response']['compaction']['phase'] == 'model'
    assert store.records[0]['response']['compaction']['model_called'] is True
    assert 'AAA' in store.records[1]['request']['messages'][1]['content']
    assert store.records[0]['usage'] == {}
    assert history[3].content == 'A' * 20000


def test_no_proactive_tool_rewrite_below_compression_threshold():
    assembler = ContextAssembler(None, None, NativePolicy())
    history = [ModelMessage('system', 'rules'), ModelMessage('user', 'task'),
               *exchange('old', 'A' * 2000), *exchange('new', 'A' * 2000)]
    result, _ = asyncio.run(assembler.compact(history, token=None,
        budget=ExecutionBudget(max_context_tokens=30000, max_output_tokens=5000), progress=None))
    assert result == history
    assert hermes_tail_budget(15000,8500) == 3000
    assert hermes_tail_budget(1000000,500000) == 25000


@pytest.mark.parametrize('name,args,body,expected', [
    ('read_file','{"path":"a"}','{"error":"denied"}', 'FAILED: denied'),
    ('terminal','{"command":"rm x"}','BLOCKED: user has NOT consented', 'do not retry'),
    ('write_file','{"path":"a","content":"new"}','{"success":false}', 'FAILED'),
    ('process_manage','{"action":"poll","session_id":"s"}','{"exit_code":2}', 'exit code 2'),
    ('custom','{"query":"one"}','x'*400, '[custom] query=one (400 chars result)'),
])
def test_hermes_formatter_keeps_failure_and_refusal_outcomes(name,args,body,expected):
    assert expected in _summarize_tool_result(name,args,body)


def test_native_artifact_recovery_handles_survive_hermes_short_summary():
    handle = '00000000-0000-0000-0000-000000000000'
    body = 'output ' * 1000 + '\nartifact:' + handle
    history = [ModelMessage('user','task'),*exchange('old',body),*exchange('new','ok')]
    pruned = trim_tool_history(history,token_budget=100)
    assert 'artifact:' + handle in pruned[2].content
    assert 'read(mode="output"' in pruned[2].content
    assert trim_tool_history(pruned,token_budget=100) == pruned


def test_native_skill_loader_uses_hermes_skill_guard_and_reload_marker():
    history = [ModelMessage('system','rules'),ModelMessage('user','load'),
               *exchange('skill','instructions ' * 1000,name='skill',arguments='{"action":"load","name":"review"}'),
               *exchange('latest','ok')]
    # Oversized protected tail overrides the normal skill guard, as in Hermes pressure pass 4.
    pruned = trim_tool_history(history,token_budget=100,input_window=10000,context_window=15000)
    assert "skill(action=\"load\", name='review')" in pruned[3].content
    assert '[SKILL_PRUNED:' in pruned[3].content
    assert trim_tool_history(pruned,token_budget=100,input_window=10000,context_window=15000) == pruned
    assert pruned[2].tool_calls == history[2].tool_calls


def test_trailing_user_correction_does_not_make_the_unread_parallel_batch_disposable():
    calls = tuple(ToolCall(str(i),'read','{}') for i in range(6))
    history = [ModelMessage('system','rules'),ModelMessage('user','task'),ModelMessage('assistant','',calls)]
    history.extend(ModelMessage('tool',chr(65+i)*500,tool_call_id=str(i)) for i in range(6))
    history.append(ModelMessage('user','use these results to verify'))
    pruned = trim_tool_history(history,token_budget=100,input_window=10000,context_window=15000)
    assert pruned == history  # Entire batch fits the 20% hard share; correction has not answered it.

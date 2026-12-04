"""Model-only tool history reduction: budgets, complete exchanges and exact-result references."""
import asyncio
from dataclasses import replace

import pytest

from nexus_core.native import NativePolicy
from nexus_core.runtime import ExecutionBudget, ModelMessage, RuntimeFault, ToolCall
from nexus_runtimes.native.context.assembler import ContextAssembler, estimate_message_tokens
from nexus_runtimes.native.context.tool_history import tool_history_budget, trim_tool_history


def exchange(identifier, content, *, name='read', arguments='{}'):
    return [ModelMessage('assistant', '', (ToolCall(identifier, name, arguments),)),
            ModelMessage('tool', content, tool_call_id=identifier, source_id='source-' + identifier)]


def test_old_preview_retains_head_tail_and_metadata_without_touching_originals():
    body = 'HEAD\n' + '长结果' * 1000 + '\nERROR: permission denied; artifact:00000000-0000-0000-0000-000000000000'
    history = [ModelMessage('user', 'task'), *exchange('old', body), *exchange('new', 'latest')]
    result = trim_tool_history(history, 1)
    assert result[2].content.startswith('[历史工具结果已省略：read] HEAD')
    assert result[2].content.endswith(body[-240:])
    assert replace(result[2], content=body) == history[2]
    assert history[2].content == body and result[-2:] == history[-2:]
    assert estimate_message_tokens(result) < estimate_message_tokens(history) // 2


def test_short_results_do_not_grow_into_longer_omission_markers():
    history = [*exchange('old', 'not found'), *exchange('new', 'ok')]
    assert trim_tool_history(history, 1, token_budget=1) == history


def test_budget_reduces_old_large_results_even_inside_the_retention_window():
    history = [*exchange('old', 'A' * 9000), *exchange('middle', 'B' * 9000), *exchange('new', 'new result')]
    result = trim_tool_history(history, 6, token_budget=1000)
    assert all('历史工具结果已省略' in result[i].content for i in (1, 3))
    assert result[-2:] == history[-2:]
    assert estimate_message_tokens(result) < 1000
    assert trim_tool_history(result, 6, token_budget=1000) == result


def test_budget_retains_newer_old_result_when_older_preview_reclaims_enough():
    history = [*exchange('old', 'A' * 12000), *exchange('middle', 'B' * 600), *exchange('new', 'ok')]
    result = trim_tool_history(history, 6, token_budget=1500)
    assert result[1] != history[1] and result[3:] == history[3:]


def test_duplicate_long_results_reference_the_latest_protected_full_copy():
    body = 'same result\n' * 200
    history = [*exchange('old', body), *exchange('new', body)]
    result = trim_tool_history(history, 6)
    assert '重复工具结果' in result[1].content and 'new' in result[1].content
    assert result[-1].content == body
    # The referenced target stays intact even under a later, tighter budget pass.
    assert trim_tool_history(result, 6, token_budget=1)[-1].content == body
    assert [m.tool_call_id for m in result] == [m.tool_call_id for m in history]


@pytest.mark.parametrize('name,arguments', [('other', '{}'), ('read', '{"path":"other"}')])
def test_equal_text_from_different_tools_or_arguments_is_not_deduplicated(name, arguments):
    history = [*exchange('old', 'R' * 2000), *exchange('new', 'R' * 2000, name=name, arguments=arguments)]
    assert trim_tool_history(history, 6) == history


def test_parallel_latest_exchange_and_ambiguous_or_orphan_results_are_protected():
    history = [*exchange('old', 'A' * 5000),
               ModelMessage('assistant', '', (ToolCall('a', 'read', '{}'), ToolCall('b', 'read', '{}'))),
               ModelMessage('tool', 'B' * 5000, tool_call_id='b'),
               ModelMessage('tool', 'C' * 5000, tool_call_id='a')]
    result = trim_tool_history(history, 1, token_budget=1)
    assert result[2:] == history[2:]
    malformed = [*exchange('dup', 'D' * 4000), *exchange('dup', 'D' * 4000),
                 ModelMessage('tool', 'E' * 4000, tool_call_id='unknown'), *exchange('new', 'ok')]
    assert trim_tool_history(malformed, 1, token_budget=1) == malformed


def test_fit_reduces_tool_history_before_discarding_user_context():
    assembler = ContextAssembler(None, None, NativePolicy())
    history = [ModelMessage('system', 'rules'), ModelMessage('user', 'keep this question'),
               *exchange('old', 'A' * 9000), *exchange('new', 'latest result')]
    result, estimate, omitted = assembler.fit_token_budget(history, definitions=(), token_budget=1000)
    assert estimate <= 1000 and omitted == 0
    assert result[:2] == history[:2] and result[-2:] == history[-2:]
    assert history[3].content == 'A' * 9000


def test_large_latest_result_still_obeys_full_request_limit():
    assembler = ContextAssembler(None, None, NativePolicy())
    history = [ModelMessage('system', 'rules'), ModelMessage('user', 'task'), *exchange('new', 'N' * 9000)]
    with pytest.raises(RuntimeFault, match='model_context_exceeded'):
        assembler.fit_token_budget(history, definitions=(), token_budget=500, failure_code='model_context_exceeded')
    assert tool_history_budget(1000) == 200 and tool_history_budget(1000000) == 32768


def test_bounded_sending_view_avoids_unnecessary_paid_summary():
    assembler = ContextAssembler(None, None, NativePolicy())
    assembler.freeze(())
    history = [ModelMessage('system', 'rules'), ModelMessage('user', 'task'),
               *exchange('old', 'A' * 20000), *exchange('new', 'latest')]
    # A summary would require a model/store, so this also proves the early pressure check is used.
    result, omitted = asyncio.run(assembler.compact(history, token=None,
        budget=ExecutionBudget(max_context_tokens=2000, max_output_tokens=500), progress=None))
    assert result == history and omitted == 0


def test_duplicate_output_does_not_evict_unique_history_that_fits_after_deduplication():
    body = 'R' * 6000
    history = [*exchange('unique', 'U' * 1000, arguments='{"unique":true}'),
               *exchange('old', body), *exchange('new', body)]
    result = trim_tool_history(history, 6, token_budget=2700)
    assert result[1].content == history[1].content
    assert '重复工具结果' in result[3].content
    assert result[-1].content == body

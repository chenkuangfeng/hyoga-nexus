"""Working references appear only with content, after the unchanged source history."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from nexus_core.native import NativePolicy
from nexus_core.runtime import ModelMessage, ToolCall
from nexus_runtimes.native.context.assembler import ContextAssembler
from nexus_runtimes.native.context.working import WorkingMemory


@pytest.mark.parametrize('turn', [1, 2, 3, 4])
@pytest.mark.parametrize('state', [{}, {'history_info': [' ', '\n'], 'key_info': ' \n'}])
def test_empty_working_memory_produces_no_envelope(turn, state):
    assert WorkingMemory(state, NativePolicy()).anchor(turn) == ''


def test_recorded_summary_obeys_odd_turn_schedule():
    working = WorkingMemory({}, NativePolicy())
    working.record('<summary>Verified result</summary>')
    assert '<history>\n[Agent] Verified result\n</history>' in working.anchor(3)
    assert working.anchor(2) == ''


def test_earlier_history_retains_four_turn_schedule():
    working = WorkingMemory({'history_info': [f'[Agent] step {i}' for i in range(31)]}, NativePolicy())
    assert '<earlier_context>' in working.anchor(5)
    assert '<earlier_context>' not in working.anchor(3)
    assert '[Agent] step 30' in working.anchor(3)
    assert working.anchor(2) == ''


def test_checkpoint_is_available_without_history_and_remains_bounded():
    working = WorkingMemory({'key_info': 'x' * 9000}, NativePolicy())
    anchor = working.anchor(2)
    assert '<key_info>' + 'x' * 8000 + '</key_info>' in anchor
    assert '<history>' not in anchor
    assert 'Current turn: 2' in anchor


@pytest.mark.parametrize(('turn', 'reminder'), [
    (15, 'Review authorized long-term memory'),
    (17, 'Review verified context'),
    (41, 'Review key findings'),
    (175, 'Long task: summarize progress'),
])
def test_reminders_are_retained_without_history(turn, reminder):
    anchor = WorkingMemory({}, NativePolicy()).anchor(turn)
    assert reminder in anchor
    assert '<history>' not in anchor


def test_disabled_working_memory_suppresses_all_content():
    working = WorkingMemory({'key_info': 'checkpoint'}, NativePolicy(working_memory=False))
    assert working.anchor(175) == ''


def test_reminders_respect_memory_and_ask_user_capabilities():
    gated = WorkingMemory({}, NativePolicy(), memory_enabled=False, can_ask_user=False)
    assert gated.anchor(15) == ''
    assert gated.anchor(175) == ''
    assert 'Review verified context' in gated.anchor(17)


def test_default_view_omits_empty_reference_then_appends_without_accumulating():
    history = [ModelMessage('system', 'rules'), ModelMessage('user', 'question'),
               ModelMessage('assistant', '', (ToolCall('c1', 'read', '{}'),)),
               ModelMessage('tool', 'result', tool_call_id='c1')]
    original = deepcopy(history)
    state = {}
    working = WorkingMemory(state, NativePolicy())
    assembler = ContextAssembler(None, SimpleNamespace(), NativePolicy())
    assembler.freeze(())
    assert assembler.view(history, working=working, turn=1).messages == history
    working.record('Verified result')
    saved = deepcopy(state)
    first = assembler.view(history, working=working, turn=3).messages
    second = assembler.view(history, working=working, turn=5).messages
    assert first[:-1] == second[:-1] == history == original
    assert first[-1].context_source == second[-1].context_source == 'runtime:working_memory'
    assert first[-1].content != second[-1].content
    assert state == saved


def test_checkpoint_refresh_keeps_history_summary_and_complete_tool_exchange():
    from nexus_runtimes.native.context.working import apply_checkpoint
    history = [ModelMessage('system', 'rules'), ModelMessage('user', 'Historical summary: early constraint'),
               ModelMessage('user', 'current question'),
               ModelMessage('assistant', '', (ToolCall('c1', 'read', '{}'),)),
               ModelMessage('tool', 'verified result', tool_call_id='c1')]
    first = apply_checkpoint(history, 'progress one')
    second = apply_checkpoint(first, 'progress two')
    assert first[:-1] == second[:-1] == history
    assert second[-1].context_source == 'session:checkpoint'
    assert 'progress two' in second[-1].content
    assert 'progress one' not in '\n'.join(m.content for m in second)
    assert len(history) == 5

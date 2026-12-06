"""Only current user configuration is accepted; internal guards remain active."""
from dataclasses import asdict
import pytest
from nexus_core.native import NativePolicy
from nexus_core.native.tool_context import tool_context_budget
from nexus_platform.runs import settings as native_settings

@pytest.mark.parametrize('name', ['tool_output_inline_limit', 'tool_preview_chars', 'summary_max_chars',
 'compact_high_ratio', 'compact_low_ratio', 'compact_threshold_tokens', 'compact_budget_version',
 'summary_timeout_seconds', 'summarize_context', 'tool_result_window_rounds', 'empty_retries'])
def test_retired_public_fields_are_not_constructor_or_preference_inputs(name):
    assert name not in asdict(NativePolicy())
    with pytest.raises(TypeError): NativePolicy(**{name: 1})
    with pytest.raises(ValueError): native_settings.validate({'budgets': {}, 'behavior': {name: 1}})

def test_preferences_do_not_duplicate_space_budgets_or_retries():
    defaults = native_settings.defaults()
    assert defaults['budgets'] == {}
    assert 'model_retries' not in defaults['behavior']
    assert not set(defaults['behavior']) - set(native_settings.LABELS)

def test_tool_budget_uses_one_window_and_preserves_bounded_preview_and_page():
    small, large = tool_context_budget(10000), tool_context_budget(200000)
    assert small.turn < large.turn
    assert small.inline <= small.turn and small.preview <= small.inline and small.page <= small.turn
    assert large.turn <= 20000 and large.page <= 4000

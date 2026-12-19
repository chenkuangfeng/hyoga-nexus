"""Agent-level generation parameters stored in ``budgets['generation']``.

Reference: WeKnora ``CustomAgentConfig`` keeps ``temperature`` and ``reasoning_effort`` on the agent.
Nexus model profiles also carry these keys in their ``options``. The agent value wins when set; an
unset key falls back to the model profile. Values are snapshotted with the published agent version,
so editing an agent never changes Runs of versions already in use.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

GENERATION_KEY = 'generation'
#: ``off`` disables reasoning for this agent: the merged options carry no ``reasoning_effort``.
#: ``auto`` follows the model profile (no override); other levels are sent to the provider as is.
REASONING_EFFORTS = ('off', 'auto', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
TEMPERATURE_RANGE = (0.0, 2.0)


def validate_generation(budgets: Mapping[str, Any]) -> None:
    """Reject unknown keys and out-of-range values in ``budgets['generation']``.

    A missing or empty group is valid. Raises ``ValueError`` (reported as 422) with a message that
    names the offending key but never echoes the submitted value.
    """
    generation = budgets.get(GENERATION_KEY)
    if generation is None:
        return
    if not isinstance(generation, dict):
        raise ValueError('Agent generation settings must be an object')
    unknown = set(generation) - {'temperature', 'reasoning_effort'}
    if unknown:
        raise ValueError('Unknown agent generation setting')
    temperature = generation.get('temperature')
    if temperature is not None:
        if isinstance(temperature, bool) or not isinstance(temperature, (int, float)) or not math.isfinite(temperature):
            raise ValueError('temperature must be a number')
        low, high = TEMPERATURE_RANGE
        if not low <= temperature <= high:
            raise ValueError('temperature must be between 0 and 2')
    effort = generation.get('reasoning_effort')
    if effort is not None and effort not in REASONING_EFFORTS:
        raise ValueError('reasoning_effort is not supported')


def validate_runtime_overrides(budgets: Mapping[str, Any]) -> None:
    """Validate agent overrides. Model timeout and retries belong to the space."""
    from nexus_platform.runs.runtime_policy import AGENT_FIELDS, BUDGET_FIELDS
    from dataclasses import asdict
    from nexus_core.native import NativePolicy
    from nexus_platform.agents.codex import validate_codex
    validate_codex(budgets.get('codex', {}))
    if set(budgets) - (AGENT_FIELDS | {'codex', 'behavior', 'memory', 'generation'}):
        raise ValueError('Unknown agent runtime setting')
    behavior = budgets.get('behavior', {})
    if not isinstance(behavior, dict) or 'model_retries' in behavior:
        raise ValueError('Model retries are owned by the space')
    if set(behavior) - (set(asdict(NativePolicy())) - {'model_retries'}):
        raise ValueError('Unknown agent behavior setting')
    # 界面以开关暴露该键；字符串等真值不得被静默当作开启。
    if 'working_memory' in behavior and type(behavior['working_memory']) is not bool:
        raise ValueError('working_memory must be a boolean')
    for name in AGENT_FIELDS & budgets.keys():
        value = budgets[name]
        low, high = BUDGET_FIELDS[name]
        if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high or name != 'max_seconds' and type(value) is not int:
            raise ValueError('Invalid agent runtime setting')


def merged_model_options(options: Mapping[str, Any], budgets: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return model profile options overridden by the agent's generation settings.

    Unset agent keys and ``reasoning_effort = auto`` keep the profile value. ``reasoning_effort = off`` removes the key so the
    provider request carries no reasoning parameter. Invalid stored values are ignored rather than
    sent, because a published version was already validated and only legacy rows could differ.
    """
    merged = dict(options or {})
    generation = (budgets or {}).get(GENERATION_KEY)
    if not isinstance(generation, dict):
        return merged
    temperature = generation.get('temperature')
    if isinstance(temperature, (int, float)) and not isinstance(temperature, bool):
        merged['temperature'] = temperature
    effort = generation.get('reasoning_effort')
    if effort == 'off':
        merged.pop('reasoning_effort', None)
    elif effort in REASONING_EFFORTS and effort != 'auto':
        merged['reasoning_effort'] = effort
    return merged

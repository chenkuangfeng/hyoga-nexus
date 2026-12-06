"""Six space-owned settings and four agent overrides; no platform inheritance."""
from copy import deepcopy
from dataclasses import asdict, fields
import math
from nexus_core.native import NativePolicy
from nexus_core.runtime import ExecutionBudget
from nexus_platform.errors import InvalidConfiguration

BUDGET_FIELDS = {'max_rounds': (1, 1000), 'max_tokens': (0, 10000000),
                 'max_output_tokens': (1, 128000), 'max_seconds': (1, 86400),
                 'model_timeout_seconds': (1, 86400)}
BEHAVIOR_FIELDS = {'model_retries': (0, 5)}
AGENT_FIELDS = frozenset({'max_rounds', 'max_tokens', 'max_output_tokens', 'max_seconds'})
FLOAT_FIELDS = frozenset({'max_seconds', 'model_timeout_seconds'})


def baseline() -> dict:
    """Fresh complete settings for each independently owned space."""
    budgets, behavior = asdict(ExecutionBudget()), asdict(NativePolicy())
    return {'budgets': {k: budgets[k] for k in BUDGET_FIELDS},
            'behavior': {k: behavior[k] for k in BEHAVIOR_FIELDS}}


def validate(defaults: dict) -> dict:
    """Validate all six fields atomically; reject unknown or incomplete documents."""
    if not isinstance(defaults, dict) or set(defaults) != {'budgets', 'behavior'}:
        raise ValueError('Expected space runtime defaults')
    for group, fields in (('budgets', BUDGET_FIELDS), ('behavior', BEHAVIOR_FIELDS)):
        values = defaults[group]
        if not isinstance(values, dict) or set(values) != set(fields):
            raise ValueError('Expected complete space runtime defaults')
        for key, (low, high) in fields.items():
            value = values[key]
            if (type(value) not in (int, float) or not math.isfinite(value)
                    or (key not in FLOAT_FIELDS and type(value) is not int) or not low <= value <= high):
                raise ValueError(f'Invalid runtime setting: {key}')
    return deepcopy(defaults)


def resolve(agent_budgets: dict, policy: dict) -> dict:
    """Project immutable published JSON onto the current contract, then freeze space defaults.

    Published versions may contain fields no longer configurable. Only current dataclass
    fields may reach NativePolicy; no retired values select historical algorithms. Malformed
    current values raise a controlled 422 before the submission transaction writes anything.
    """
    defaults = validate(policy['defaults'])
    if not isinstance(agent_budgets, dict) or not isinstance(agent_budgets.get('behavior', {}), dict):
        raise InvalidConfiguration('Agent runtime configuration must contain valid objects')
    supported = {field.name for field in fields(NativePolicy)} - {'model_retries'}
    merged = deepcopy({k: v for k, v in agent_budgets.items() if k in AGENT_FIELDS | {'memory', 'generation'}})
    merged['behavior'] = deepcopy({k: v for k, v in agent_budgets.get('behavior', {}).items() if k in supported})
    try:
        from nexus_platform.agents.generation import validate_runtime_overrides
        validate_runtime_overrides(merged)
        for name in BUDGET_FIELDS:
            if name not in AGENT_FIELDS or name not in merged:
                merged[name] = defaults['budgets'][name]
        merged['behavior'].update(defaults['behavior'])
        ExecutionBudget(**{k: merged[k] for k in BUDGET_FIELDS})
        NativePolicy(**merged['behavior'])
    except (TypeError, ValueError):
        raise InvalidConfiguration('Agent runtime configuration is invalid; update and publish the agent') from None
    return merged

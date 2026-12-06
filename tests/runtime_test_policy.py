"""Test-only injection of internal guard constants; never enables retired public settings."""
from dataclasses import fields
from nexus_core.native import NativePolicy


def policy(**values):
    public = {f.name for f in fields(NativePolicy)}
    instance = NativePolicy(**{k: v for k, v in values.items() if k in public})
    for name, value in values.items():
        if name not in public:
            if name not in NativePolicy.__dataclass_fields__ or not hasattr(NativePolicy, name):
                raise TypeError(f'Unknown internal test policy: {name}')
            object.__setattr__(instance, name, value)
    return instance


def budget(**values):
    """Inject execution guard constants in unit tests without restoring public budget fields."""
    from nexus_core.runtime import ExecutionBudget
    public = {f.name for f in fields(ExecutionBudget)}
    instance = ExecutionBudget(**{k: v for k, v in values.items() if k in public})
    for name, value in values.items():
        if name not in public:
            if name not in ('max_errors', 'max_model_attempts'):
                raise TypeError(f'Unknown internal test budget: {name}')
            setattr(instance, name, value)
    return instance

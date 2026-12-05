"""Platform Native policy, validated centrally and frozen when a Run is submitted.

An absent agent key inherits; explicit zero retains its documented unlimited/auto
meaning until hard limits are applied. No published agent version is rewritten.
"""
from copy import deepcopy
from dataclasses import asdict
import math
from typing import Any

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from nexus_core.native import NativePolicy
from nexus_core.platform import Principal, SYSTEM_TENANT_ID
from nexus_core.runtime import ExecutionBudget
from nexus_platform.authz.audit import audit
from nexus_platform.errors import Conflict, Forbidden
from nexus_platform.identity.service import resolve_user
from nexus_platform.persistence.models import GlobalRuntimeSettingsRecord, UserRecord

FLOAT_FIELDS = frozenset({'max_seconds', 'model_timeout_seconds', 'retry_delay_seconds',
                          'max_retry_delay_seconds', 'compact_high_ratio', 'compact_low_ratio'})

# name: (minimum, supported maximum). Zero has field-specific semantics for optional limits and thresholds.
BUDGET_FIELDS = {
    'max_rounds': (1, 1000), 'max_tokens': (0, 10000000),
    'max_output_tokens': (1, 128000), 'max_seconds': (1, 86400),
    'model_timeout_seconds': (1, 86400), 'max_errors': (1, 10000),
    'max_model_attempts': (0, 100000),
}
BEHAVIOR_FIELDS = {
    'model_retries': (0, 5), 'empty_retries': (0, 5), 'max_continuations': (0, 5),
    'retry_delay_seconds': (0, 60), 'max_retry_delay_seconds': (0, 60),
    'tool_repeat_warn_at': (0, 50), 'tool_repeat_stop_at': (0, 50),
    'tool_failure_stop_at': (0, 50), 'tool_turn_budget_chars': (0, 500000),
    'tool_output_inline_limit': (200, 100000), 'tool_preview_chars': (0, 100000),
    'tool_output_page_chars': (500, 20000),
    'compact_high_ratio': (0.5, 1), 'compact_low_ratio': (0.1, 1),
    'compact_threshold_tokens': (0, 2000000),
    'summary_max_chars': (500, 32000), 'compact_budget_version': (1, 2), 'summary_timeout_seconds': (1, 3600),
}


def baseline() -> dict[str, dict[str, Any]]:
    """Fresh code fallback for the administratively managed fields only."""
    budget, behavior = asdict(ExecutionBudget()), asdict(NativePolicy())
    behavior['compact_budget_version'] = 2
    return {'budgets': {k: budget[k] for k in BUDGET_FIELDS},
            'behavior': {k: behavior[k] for k in BEHAVIOR_FIELDS}}


def read_policy(db: Session) -> dict[str, Any]:
    """Read within the caller's transaction. Missing singleton means version zero."""
    row = db.get(GlobalRuntimeSettingsRecord, 1)
    defaults = baseline()
    if row:
        for group in defaults:
            defaults[group].update(row.defaults.get(group, {}))
    defaults['behavior'].pop('tool_result_window_rounds', None)
    return {'version': row.version if row else 0, 'defaults': defaults,
            'hard_limits': deepcopy(row.hard_limits) if row else {}}


def _numbers(values: dict, fields: dict, *, caps: bool = False) -> None:
    if not isinstance(values, dict) or set(values) - set(fields):
        raise ValueError('Unknown runtime setting')
    for key, value in values.items():
        low, high = fields[key]
        if caps:
            low = max(1, low)
        if (type(value) not in (int, float) or not math.isfinite(value)
                or (key not in FLOAT_FIELDS and type(value) is not int)
                or not low <= value <= high):
            raise ValueError(f'Invalid runtime setting: {key}')


def validate(defaults: dict, hard_limits: dict) -> dict:
    """Validate the complete policy; raise ValueError without persisting partial edits."""
    if not isinstance(defaults, dict) or set(defaults) != {'budgets', 'behavior'}:
        raise ValueError('Expected budgets and behavior defaults')
    base = baseline()
    for group, fields in (('budgets', BUDGET_FIELDS), ('behavior', BEHAVIOR_FIELDS)):
        _numbers(defaults[group], fields)
        base[group].update(defaults[group])
    _numbers(hard_limits, BUDGET_FIELDS, caps=True)
    ExecutionBudget(**base['budgets'])
    NativePolicy(**base['behavior'])
    for key, cap in hard_limits.items():
        value = base['budgets'][key]
        if key == 'max_model_attempts' and value == 0:
            value = base['budgets']['max_rounds'] * (base['behavior']['model_retries'] + 1)
        # Unlimited tokens can be bounded by an explicit platform ceiling.
        if value > cap:
            raise ValueError(f'Default exceeds hard limit: {key}')
    return base


def resolve(agent_budgets: dict, policy: dict) -> dict:
    """Return an independent effective budget; resolve automatic requests before capping."""
    merged = deepcopy(agent_budgets)
    merged.update(policy['defaults']['budgets'] | {k: v for k, v in agent_budgets.items() if k in BUDGET_FIELDS})
    merged['behavior'] = policy['defaults']['behavior'] | deepcopy(agent_budgets.get('behavior', {}))
    # Reject malformed overrides before a ceiling could conceal their original type/value.
    for key in BUDGET_FIELDS:
        value = merged[key]
        if (type(value) not in (int, float) or not math.isfinite(value)
                or (key not in FLOAT_FIELDS and type(value) is not int)):
            raise ValueError(f'Invalid runtime setting: {key}')
    ExecutionBudget(**{k: merged[k] for k in BUDGET_FIELDS})
    caps = policy['hard_limits']
    # Resolve request auto mode after the effective round ceiling, independent of JSON key order.
    for key in sorted(caps, key=lambda name: name == 'max_model_attempts'):
        cap = caps[key]
        value = merged[key]
        if key == 'max_model_attempts' and value == 0:
            value = merged['max_rounds'] * (merged['behavior'].get('model_retries', 2) + 1)
        merged[key] = cap if key == 'max_tokens' and value == 0 else min(value, cap)
    ExecutionBudget(**{k: merged[k] for k in BUDGET_FIELDS})
    NativePolicy(**merged['behavior'])
    return merged


def _admin(db: Session, principal: Principal) -> UserRecord:
    user = resolve_user(db, principal)
    if not user.is_platform_admin:
        raise Forbidden('platform_admin_required')
    return user


def load(db: Session, principal: Principal) -> dict:
    """Read global configuration only after checking current platform administrator status."""
    with db.begin():
        _admin(db, principal)
        policy = read_policy(db)
        policy['fields'] = {
            group: [{'name': k, 'min': limits[0], 'max': limits[1],
                     'integer': k not in FLOAT_FIELDS} for k, limits in fields.items()]
            for group, fields in (('budgets', BUDGET_FIELDS), ('behavior', BEHAVIOR_FIELDS))}
        return policy


def save(db: Session, principal: Principal, defaults: dict, hard_limits: dict, expected_version: int) -> dict:
    """Compare-and-swap one policy and its audit record atomically; stale writes raise Conflict."""
    with db.begin():
        user = _admin(db, principal)
        normalized = validate(defaults, hard_limits)
        if type(expected_version) is not int or expected_version < 0:
            raise ValueError('Invalid expected version')
        if expected_version == 0:
            try:
                with db.begin_nested():
                    db.add(GlobalRuntimeSettingsRecord(id=1, version=1, defaults=normalized, hard_limits=hard_limits))
                    db.flush()
            except IntegrityError:
                raise Conflict('runtime_settings_changed') from None
        else:
            changed = db.execute(update(GlobalRuntimeSettingsRecord).where(
                GlobalRuntimeSettingsRecord.id == 1, GlobalRuntimeSettingsRecord.version == expected_version
            ).values(version=expected_version + 1, defaults=normalized, hard_limits=hard_limits))
            if changed.rowcount != 1:
                raise Conflict('runtime_settings_changed')
        # Audit lives in the existing reserved system space, never in an arbitrary tenant.
        from nexus_platform.system import ensure_system_tenant
        ensure_system_tenant(db)
        audit(db, SYSTEM_TENANT_ID, user.id, 'runtime.settings_updated', 'runtime_settings', '1',
              {'version': expected_version + 1, 'defaults': normalized, 'hard_limits': hard_limits})
    return load(db, principal)

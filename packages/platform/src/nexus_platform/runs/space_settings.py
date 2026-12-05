"""Space-owned Native defaults, inherited dynamically and frozen only at Run submission."""
from __future__ import annotations

from copy import deepcopy
from uuid import UUID
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from nexus_core.platform import Principal
from nexus_platform.authz.audit import audit
from nexus_platform.errors import Conflict, Forbidden
from nexus_platform.identity.service import resolve_user, require_membership, require_tenant
from nexus_platform.persistence.models import TenantRuntimeSettingsRecord
from . import global_settings


def read_policy(db: Session, tenant_id: UUID) -> dict:
    """Read a composite policy inside an already authorized transaction; never mutate either row."""
    policy = global_settings.read_policy(db)
    row = db.get(TenantRuntimeSettingsRecord, tenant_id)
    policy['space_version'] = row.version if row else 0
    if row:
        for group in ('budgets', 'behavior'):
            policy['defaults'][group].update(deepcopy(row.overrides.get(group, {})))
    return policy


def _admin(db: Session, principal: Principal, tenant_id: UUID):
    """A platform role alone does not grant space settings access."""
    user = resolve_user(db, principal)
    require_tenant(db, tenant_id)
    member = require_membership(db, tenant_id, user.id)
    if member.role not in ('owner', 'admin'):
        raise Forbidden('space_runtime_admin_required')
    return user


def _view(db: Session, tenant_id: UUID) -> dict:
    policy = read_policy(db, tenant_id)
    inherited = global_settings.read_policy(db)
    row = db.get(TenantRuntimeSettingsRecord, tenant_id)
    return {'version': policy['space_version'], 'global_version': policy['version'],
        'defaults': policy['defaults'], 'inherited_defaults': inherited['defaults'],
        'overrides': deepcopy(row.overrides) if row else {'budgets': {}, 'behavior': {}},
        'hard_limits': policy['hard_limits'],
        'fields': {group: [{'name': k, 'min': limits[0], 'max': limits[1],
                           'integer': k not in global_settings.FLOAT_FIELDS} for k, limits in fields.items()]
            for group, fields in (('budgets', global_settings.BUDGET_FIELDS), ('behavior', global_settings.BEHAVIOR_FIELDS))}}


def load(db: Session, principal: Principal, tenant_id: UUID) -> dict:
    """Return effective defaults, editable partial overrides and read-only platform ceilings."""
    with db.begin():
        _admin(db, principal, tenant_id)
        return _view(db, tenant_id)


def save(db: Session, principal: Principal, tenant_id: UUID, overrides: dict, expected_version: int) -> dict:
    """CAS-save one space after validating combined defaults and current platform ceilings.

    Missing numeric keys inherit; unknown fields and attempts to write platform ceilings are rejected.
    Empty groups reset that group's overrides without changing global defaults or another space.
    """
    with db.begin():
        user = _admin(db, principal, tenant_id)
        if type(expected_version) is not int or expected_version < 0:
            raise ValueError('Invalid expected version')
        if not isinstance(overrides, dict) or set(overrides) != {'budgets', 'behavior'}:
            raise ValueError('Expected budgets and behavior overrides')
        inherited = global_settings.read_policy(db)
        combined = deepcopy(inherited['defaults'])
        for group, fields in (('budgets', global_settings.BUDGET_FIELDS), ('behavior', global_settings.BEHAVIOR_FIELDS)):
            global_settings._numbers(overrides[group], fields)
            combined[group].update(overrides[group])
        global_settings.validate(combined, inherited['hard_limits'])
        clean = deepcopy(overrides)
        if expected_version == 0:
            try:
                with db.begin_nested():
                    db.add(TenantRuntimeSettingsRecord(tenant_id=tenant_id, version=1, overrides=clean))
                    db.flush()
            except IntegrityError:
                raise Conflict('space_runtime_settings_changed') from None
        else:
            changed = db.execute(update(TenantRuntimeSettingsRecord).where(
                TenantRuntimeSettingsRecord.tenant_id == tenant_id,
                TenantRuntimeSettingsRecord.version == expected_version).values(
                    version=expected_version + 1, overrides=clean))
            if changed.rowcount != 1:
                raise Conflict('space_runtime_settings_changed')
        audit(db, tenant_id, user.id, 'space.runtime_settings_updated', 'tenant', str(tenant_id),
              {'version': expected_version + 1, 'global_version': inherited['version']})
        return _view(db, tenant_id)

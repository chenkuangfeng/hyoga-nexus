"""Independent space Native defaults, frozen only at Run submission."""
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
from . import runtime_policy


def read_policy(db: Session, tenant_id: UUID) -> dict:
    """Read independent defaults within the authorized caller transaction."""
    row = db.get(TenantRuntimeSettingsRecord, tenant_id)
    return {'version': row.version if row else 0,
            'defaults': runtime_policy.with_legacy_defaults(deepcopy(row.defaults)) if row else runtime_policy.baseline()}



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
    return {**policy, 'fields': {
        group: [{'name': k, 'min': limits[0], 'max': limits[1],
                 'integer': k not in runtime_policy.FLOAT_FIELDS} for k, limits in fields.items()]
        for group, fields in (('budgets', runtime_policy.BUDGET_FIELDS), ('behavior', runtime_policy.BEHAVIOR_FIELDS))}}



def load(db: Session, principal: Principal, tenant_id: UUID) -> dict:
    """Return the independent settings to a current space administrator."""
    with db.begin():
        _admin(db, principal, tenant_id)
        return _view(db, tenant_id)


def save(db: Session, principal: Principal, tenant_id: UUID, defaults: dict, expected_version: int) -> dict:
    """CAS-save complete space defaults; other spaces and existing Runs remain unchanged."""
    with db.begin():
        user = _admin(db, principal, tenant_id)
        if type(expected_version) is not int or expected_version < 0:
            raise ValueError('Invalid expected version')
        clean = runtime_policy.validate(defaults)
        if expected_version == 0:
            try:
                with db.begin_nested():
                    db.add(TenantRuntimeSettingsRecord(tenant_id=tenant_id, version=1, defaults=clean))
                    db.flush()
            except IntegrityError:
                raise Conflict('space_runtime_settings_changed') from None
        else:
            changed = db.execute(update(TenantRuntimeSettingsRecord).where(
                TenantRuntimeSettingsRecord.tenant_id == tenant_id,
                TenantRuntimeSettingsRecord.version == expected_version).values(
                    version=expected_version + 1, defaults=clean))
            if changed.rowcount != 1:
                raise Conflict('space_runtime_settings_changed')
        audit(db, tenant_id, user.id, 'space.runtime_settings_updated', 'tenant', str(tenant_id),
              {'version': expected_version + 1})
        return _view(db, tenant_id)

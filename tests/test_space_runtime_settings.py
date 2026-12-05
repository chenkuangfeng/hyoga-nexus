"""Space-only runtime defaults: permission, inheritance, CAS and frozen submission behavior."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from nexus_api.main import app
from nexus_api.dependencies.platform import get_database_session, get_principal
from nexus_core.platform import Principal, TenantRole
from nexus_core.runtime import ModelChunk
from nexus_platform.errors import Conflict, Forbidden, NotFound
from nexus_platform.persistence.models import RunRecord, AuditRecord
from nexus_platform.runs import space_settings, global_settings
from nexus_platform.runs.service import create_run
from nexus_platform.runs.settings import load as personal_defaults
from nexus_platform.tenants.service import add_member, create_tenant
from test_global_runtime_settings import admin
from test_native_runtime import stack, FakeModel
from test_platform import database  # noqa: F401
from nexus_worker.__main__ import run_once


def overrides(**values):
    return {'budgets': {}, 'behavior': values}


def test_owner_and_admin_can_manage_only_their_space_and_audit(database):
    owner, tenant, _, _, _ = stack(database)
    space_admin = Principal('space-admin', 'test')
    viewer = Principal('space-viewer', 'test')
    with database() as db:
        add_member(db, owner, tenant.id, space_admin, TenantRole.ADMIN)
        add_member(db, owner, tenant.id, viewer, TenantRole.VIEWER)
        assert space_settings.load(db, space_admin, tenant.id)['version'] == 0
        saved = space_settings.save(db, space_admin, tenant.id, overrides(summary_timeout_seconds=45), 0)
        assert saved['version'] == 1 and saved['defaults']['behavior']['summary_timeout_seconds'] == 45
        with pytest.raises(Conflict):
            space_settings.save(db, owner, tenant.id, overrides(), 0)
        with pytest.raises(Forbidden):
            space_settings.load(db, viewer, tenant.id)
        with pytest.raises((Forbidden, NotFound)):
            space_settings.load(db, Principal('outsider', 'test'), tenant.id)
        platform_admin = admin(database)
        with pytest.raises((Forbidden, NotFound)):
            space_settings.load(db, platform_admin, tenant.id)
        with db.begin():
            records = list(db.scalars(select(AuditRecord).where(AuditRecord.action == 'space.runtime_settings_updated')))
            assert len(records) == 1 and records[0].tenant_id == tenant.id


def test_sparse_inheritance_global_changes_reset_and_space_isolation(database):
    owner, a, _, _, _ = stack(database)
    with database() as db:
        b = create_tenant(db, owner, 'another space')
        saved = space_settings.save(db, owner, a.id, overrides(summary_timeout_seconds=45), 0)
        assert saved['overrides'] == overrides(summary_timeout_seconds=45)
        assert space_settings.load(db, owner, b.id)['defaults']['behavior']['summary_timeout_seconds'] == 30
    platform_admin = admin(database)
    values = global_settings.baseline()
    values['behavior']['summary_timeout_seconds'] = 60
    values['behavior']['compact_threshold_tokens'] = 6000
    with database() as db:
        global_settings.save(db, platform_admin, values, {}, 0)
        effective = space_settings.load(db, owner, a.id)
        assert effective['defaults']['behavior']['summary_timeout_seconds'] == 45
        assert effective['defaults']['behavior']['compact_threshold_tokens'] == 6000
        assert effective['inherited_defaults']['behavior']['summary_timeout_seconds'] == 60
        assert space_settings.load(db, owner, b.id)['defaults']['behavior']['summary_timeout_seconds'] == 60
        reset = space_settings.save(db, owner, a.id, overrides(), 1)
        assert reset['defaults']['behavior']['summary_timeout_seconds'] == 60
        assert reset['overrides'] == overrides()
        assert global_settings.load(db, platform_admin)['defaults'] == values


@pytest.mark.parametrize('value', [True, -1, 3601, '45'])
def test_invalid_overrides_do_not_write(database, value):
    owner, tenant, _, _, _ = stack(database)
    with database() as db:
        with pytest.raises(ValueError):
            space_settings.save(db, owner, tenant.id, overrides(summary_timeout_seconds=value), 0)
        assert space_settings.load(db, owner, tenant.id)['version'] == 0


def test_space_cannot_raise_global_caps_or_add_unknown_keys(database):
    owner, tenant, _, _, _ = stack(database)
    platform_admin = admin(database)
    with database() as db:
        global_settings.save(db, platform_admin, global_settings.baseline(), {'max_rounds': 20}, 0)
        with pytest.raises(ValueError):
            space_settings.save(db, owner, tenant.id, {'budgets': {'max_rounds': 21}, 'behavior': {}}, 0)
        with pytest.raises(ValueError):
            space_settings.save(db, owner, tenant.id, overrides(unknown=1), 0)
        assert space_settings.load(db, owner, tenant.id)['hard_limits'] == {'max_rounds': 20}


def test_new_runs_freeze_space_version_and_replays_keep_existing_values(database):
    owner, tenant, session, first, _ = stack(database)
    with database() as db:
        space_settings.save(db, owner, tenant.id, overrides(summary_timeout_seconds=45), 0)
        old = db.get(RunRecord, first.id)
        assert old.config_snapshot['runtime_space_policy_version'] == 0
        assert old.config_snapshot['budgets']['behavior']['summary_timeout_seconds'] == 30
        db.rollback()
    run_once(database, 'worker', model_factory=lambda _: FakeModel([[ModelChunk('text', text='done')]]))
    with database() as db:
        second, _ = create_run(db, owner, tenant.id, session.id, message='next', idempotency_key='second')
        assert second.config_snapshot['runtime_space_policy_version'] == 1
        assert second.config_snapshot['budgets']['behavior']['summary_timeout_seconds'] == 45
        space_settings.save(db, owner, tenant.id, overrides(summary_timeout_seconds=60), 1)
        replay, replayed = create_run(db, owner, tenant.id, session.id, message='next', idempotency_key='second')
        assert replayed and replay.id == second.id
        assert replay.config_snapshot['budgets']['behavior']['summary_timeout_seconds'] == 45
        assert personal_defaults(db, owner, tenant.id)['settings']['behavior']['summary_timeout_seconds'] == 60


def test_agent_explicit_values_win_but_space_defaults_still_obey_global_ceiling():
    policy = {'defaults': global_settings.baseline(), 'hard_limits': {'max_rounds': 20}}
    policy['defaults']['budgets']['max_rounds'] = 18
    assert global_settings.resolve({}, policy)['max_rounds'] == 18
    assert global_settings.resolve({'max_rounds': 10}, policy)['max_rounds'] == 10
    assert global_settings.resolve({'max_rounds': 30}, policy)['max_rounds'] == 20


def test_api_owner_without_platform_role_can_save_and_cannot_write_caps(database):
    owner, tenant, _, _, _ = stack(database)
    def sessions():
        with database() as db: yield db
    app.dependency_overrides[get_database_session] = sessions
    app.dependency_overrides[get_principal] = lambda: owner
    client = TestClient(app)
    path = f'/api/v1/tenants/{tenant.id}/runtime-settings'
    try:
        assert client.get('/api/v1/platform/runtime-settings').status_code == 403
        assert client.get(path).status_code == 200
        body = {'overrides': overrides(summary_timeout_seconds=45), 'expected_version': 0}
        assert client.put(path, json=dict(body, hard_limits={})).status_code == 422
        assert client.put(path, json=body).status_code == 200
        assert client.put(path, json=body).status_code == 409
        assert client.put(path, json={**body, 'expected_version': True}).status_code == 422
    finally:
        client.close()
        app.dependency_overrides.clear()

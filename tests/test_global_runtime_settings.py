"""Global runtime policy: authorization, CAS, zero semantics and frozen Run execution."""
from copy import deepcopy
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_platform import database  # noqa: F401
from test_native_runtime import stack, FakeModel, run_row
from nexus_api.main import app
from nexus_api.dependencies.platform import get_database_session, get_principal
from nexus_core.platform import Principal
from nexus_core.runtime import ModelChunk
from nexus_platform.errors import Conflict, Forbidden
from nexus_platform.identity.service import resolve_user
from nexus_platform.persistence.models import AuditRecord, GlobalRuntimeSettingsRecord, RunRecord
from nexus_platform.runs import global_settings as settings
from nexus_platform.runs.service import create_run
from nexus_worker.__main__ import run_once


def admin(database):
    principal = Principal('global-admin', 'test')
    with database() as db, db.begin():
        user = resolve_user(db, principal)
        user.is_platform_admin = True
    return principal


def test_policy_permissions_optimistic_lock_and_audit(database):
    principal = admin(database)
    owner, _, _, _, _ = stack(database)
    with database() as db:
        with pytest.raises(Forbidden):
            settings.load(db, owner)
        with pytest.raises(Forbidden):
            settings.save(db, owner, settings.baseline(), {}, 0)
        initial = settings.load(db, principal)
        assert initial['version'] == 0
        defaults = initial['defaults']
        defaults['budgets']['max_seconds'] = 600
        saved = settings.save(db, principal, defaults, {'max_seconds': 900}, 0)
        assert saved['version'] == 1
        with pytest.raises(Conflict):
            settings.save(db, principal, defaults, {}, 0)
        with pytest.raises(Conflict):
            settings.save(db, principal, defaults, {}, 5)
        assert settings.load(db, principal)['hard_limits'] == {'max_seconds': 900}
        db.rollback()
        records = list(db.scalars(select(AuditRecord).where(AuditRecord.action == 'runtime.settings_updated')))
        assert len(records) == 1
        assert records[0].metadata_json['version'] == 1


@pytest.mark.parametrize('group,key,value', [
    ('budgets', 'max_rounds', True), ('budgets', 'max_seconds', float('nan')),
    ('budgets', 'max_tokens', -1), ('budgets', 'max_errors', 1.5),
    ('budgets', 'max_seconds', '100'), ('behavior', 'model_retries', 6),
    ('behavior', 'compact_low_ratio', 1), ('behavior', 'tool_turn_budget_chars', 100),
])
def test_invalid_defaults_are_rejected(group, key, value):
    defaults = settings.baseline()
    defaults[group][key] = value
    with pytest.raises(ValueError):
        settings.validate(defaults, {})


def test_unknown_keys_caps_and_interdependent_values_are_validated():
    with pytest.raises(ValueError):
        settings.validate(settings.baseline(), {'max_rounds': 0})
    with pytest.raises(ValueError):
        settings.validate(settings.baseline(), {'max_rounds': True})
    with pytest.raises(ValueError):
        settings.validate(settings.baseline(), {'unknown': 10})
    with pytest.raises(ValueError):
        settings.validate(settings.baseline(), {'max_rounds': 10})
    with pytest.raises(ValueError):
        settings.validate(settings.baseline(), {'max_model_attempts': 20})
    defaults = settings.baseline()
    defaults['behavior']['tool_preview_chars'] = 3000
    with pytest.raises(ValueError):
        settings.validate(defaults, {})


def test_inheritance_explicit_zero_and_automatic_requests_obey_ceiling():
    policy = {'defaults': settings.baseline(), 'hard_limits': {
        'max_rounds': 20, 'max_model_attempts': 40, 'max_tokens': 300000, 'max_seconds': 600}}
    policy['defaults']['budgets']['max_rounds'] = 15
    agent = {'max_rounds': 100, 'max_tokens': 0, 'max_seconds': 1000,
             'behavior': {'model_retries': 5, 'tool_access': 'strict'}, 'memory': {'enabled': False}}
    original = deepcopy(agent)
    resolved = settings.resolve(agent, policy)
    assert resolved['max_rounds'] == 20
    assert resolved['max_model_attempts'] == 40
    assert resolved['max_tokens'] == 300000
    assert resolved['max_seconds'] == 600
    assert resolved['behavior']['tool_access'] == 'strict'
    assert resolved['memory'] == {'enabled': False}
    assert agent == original
    assert settings.resolve({}, {'defaults': settings.baseline(), 'hard_limits': {}})['max_model_attempts'] == 0


def test_submission_freezes_policy_even_if_global_defaults_change_before_worker(database):
    principal = admin(database)
    defaults = settings.baseline()
    defaults['budgets'].update(max_rounds=30, max_seconds=600, max_errors=8)
    with database() as db:
        settings.save(db, principal, defaults, {'max_tokens': 200000}, 0)
    owner, tenant, session, first, _ = stack(database, budgets={'generation': {'temperature': 0.3}})
    snapshot = first.config_snapshot
    assert snapshot['runtime_policy_version'] == 1
    assert snapshot['budgets']['max_rounds'] == 30
    assert snapshot['budgets']['max_tokens'] == 200000
    defaults['budgets']['max_rounds'] = 50
    with database() as db:
        settings.save(db, principal, defaults, {}, 1)
        second, _ = create_run(db, owner, tenant.id, session.id, message='Next', idempotency_key='second')
        replay, reused = create_run(db, owner, tenant.id, session.id, message='Hello', idempotency_key='first')
    assert reused and replay.config_snapshot == snapshot
    assert second.config_snapshot['budgets']['max_rounds'] == 50
    seen = []
    def model_factory(context):
        seen.append(context.budgets)
        return FakeModel([[ModelChunk('text', text='Done')]])
    run_once(database, 'worker', model_factory=model_factory)
    assert seen[0]['max_rounds'] == 30
    assert seen[0]['max_seconds'] == 600
    assert run_row(database, first.id).status == 'completed'


def test_legacy_snapshot_does_not_retroactively_inherit(database):
    principal = admin(database)
    _, _, _, run, _ = stack(database, budgets={'max_rounds': 7})
    with database() as db, db.begin():
        row = db.get(RunRecord, run.id)
        row.config_snapshot = {k: v for k, v in row.config_snapshot.items()
                               if k not in ('runtime_policy_version', 'runtime_hard_limits')}
    defaults = settings.baseline()
    defaults['budgets']['max_rounds'] = 50
    with database() as db:
        settings.save(db, principal, defaults, {}, 0)
    seen = []
    def model_factory(context):
        seen.append(context.budgets)
        return FakeModel([[ModelChunk('text', text='Done')]])
    run_once(database, 'worker', model_factory=model_factory)
    assert seen[0]['max_rounds'] == 7


def test_api_checks_platform_admin_and_rejects_coercion(database):
    principal = admin(database)
    owner, _, _, _, _ = stack(database)
    def db_session():
        with database() as db:
            yield db
    app.dependency_overrides[get_database_session] = db_session
    app.dependency_overrides[get_principal] = lambda: owner
    client = TestClient(app)
    try:
        assert client.get('/api/v1/platform/runtime-settings').status_code == 403
        app.dependency_overrides[get_principal] = lambda: principal
        assert client.get('/api/v1/platform/runtime-settings').status_code == 200
        body = {'defaults': settings.baseline(), 'hard_limits': {'max_rounds': True}, 'expected_version': 0}
        assert client.put('/api/v1/platform/runtime-settings', json=body).status_code in (400, 422)
        body['hard_limits'] = {}
        assert client.put('/api/v1/platform/runtime-settings', json=body).status_code == 200
        assert client.put('/api/v1/platform/runtime-settings', json=body).status_code == 409
    finally:
        client.close()
        app.dependency_overrides.clear()


def test_request_ceiling_uses_capped_rounds_regardless_of_document_key_order():
    policy = {'defaults': settings.baseline(),
              'hard_limits': {'max_model_attempts': 100, 'max_rounds': 2}}
    assert settings.resolve({'max_rounds': 20, 'behavior': {'model_retries': 2}}, policy)['max_model_attempts'] == 6


def test_fractional_timeout_and_retry_delay_are_supported():
    defaults = settings.baseline()
    defaults['budgets']['model_timeout_seconds'] = 1.5
    defaults['behavior']['retry_delay_seconds'] = 0.5
    assert settings.validate(defaults, {})['behavior']['retry_delay_seconds'] == 0.5


def test_hard_limits_do_not_hide_malformed_agent_overrides():
    with pytest.raises(ValueError):
        settings.resolve({'max_rounds': True}, {'defaults': settings.baseline(), 'hard_limits': {'max_rounds': 1}})

"""Independent space defaults: membership, CAS, isolation and immutable Run submission."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from nexus_api.main import app
from nexus_api.dependencies.platform import get_database_session, get_principal
from nexus_core.platform import Principal, TenantRole
from nexus_core.runtime import ModelChunk
from nexus_platform.errors import Conflict, Forbidden, NotFound
from nexus_platform.persistence.models import RunRecord, AuditRecord
from nexus_platform.runs import space_settings, runtime_policy
from nexus_platform.runs.service import create_run
from nexus_platform.runs.settings import load as personal_defaults
from nexus_platform.tenants.service import add_member, create_tenant
from test_native_runtime import stack, FakeModel
from test_platform import database  # noqa: F401
from nexus_worker.__main__ import run_once


def test_owner_admin_membership_cas_and_isolation(database):
    owner, a, _, _, _ = stack(database)
    admin, viewer = Principal('space-admin', 'test'), Principal('viewer', 'test')
    with database() as db:
        b = create_tenant(db, owner, 'another space')
        add_member(db, owner, a.id, admin, TenantRole.ADMIN)
        add_member(db, owner, a.id, viewer, TenantRole.VIEWER)
        current = space_settings.load(db, admin, a.id)
        assert sum(len(g) for g in current['defaults'].values()) == 7
        assert current['defaults']['budgets']['compaction_threshold_percent'] == 80
        current['defaults']['budgets']['compaction_threshold_percent'] = 70
        current['defaults']['budgets']['max_seconds'] = 900
        result = space_settings.save(db, admin, a.id, current['defaults'], current['version'])
        assert result['version'] == current['version'] + 1
        assert result['defaults']['budgets']['compaction_threshold_percent'] == 70
        assert space_settings.load(db, owner, b.id)['defaults']['budgets']['max_seconds'] == 600
        assert not {'hard_limits', 'global_version', 'inherited_defaults', 'overrides'} & result.keys()
        a_id, b_id = a.id, b.id
        with pytest.raises(Conflict):
            space_settings.save(db, owner, a.id, current['defaults'], current['version'])
        with pytest.raises(Forbidden): space_settings.load(db, viewer, a_id)
        with pytest.raises((Forbidden, NotFound)): space_settings.load(db, admin, b_id)
        with db.begin():
            assert len(list(db.scalars(select(AuditRecord).where(AuditRecord.action == 'space.runtime_settings_updated')))) == 1


@pytest.mark.parametrize('value', [True, -1, 86401, '45'])
def test_invalid_complete_settings_leave_version_unchanged(database, value):
    owner, tenant, _, _, _ = stack(database)
    with database() as db:
        initial = space_settings.load(db, owner, tenant.id)
        initial['defaults']['budgets']['model_timeout_seconds'] = value
        with pytest.raises(ValueError): space_settings.save(db, owner, tenant.id, initial['defaults'], initial['version'])
        assert space_settings.load(db, owner, tenant.id)['version'] == initial['version']


def test_new_runs_freeze_space_settings_and_replays_keep_snapshot(database):
    owner, tenant, session, first, _ = stack(database)
    with database() as db:
        initial = space_settings.load(db, owner, tenant.id)
        initial['defaults']['behavior']['model_retries'] = 0
        initial['defaults']['budgets']['compaction_threshold_percent'] = 70
        space_settings.save(db, owner, tenant.id, initial['defaults'], initial['version'])
    seen = []
    def model(context):
        seen.append(context.budgets)
        return FakeModel([[ModelChunk('text', text='done')]])
    run_once(database, 'worker', model_factory=model)
    assert seen[0]['behavior']['model_retries'] == 2
    assert seen[0]['compaction_threshold_percent'] == 80
    with database() as db:
        second, _ = create_run(db, owner, tenant.id, session.id, message='next', idempotency_key='second')
        assert second.config_snapshot['budgets']['behavior']['model_retries'] == 0
        assert second.config_snapshot['budgets']['compaction_threshold_percent'] == 70
        assert 'runtime_policy_version' not in second.config_snapshot
        initial = space_settings.load(db, owner, tenant.id)
        initial['defaults']['behavior']['model_retries'] = 3
        space_settings.save(db, owner, tenant.id, initial['defaults'], initial['version'])
        replay, replayed = create_run(db, owner, tenant.id, session.id, message='next', idempotency_key='second')
        assert replayed and replay.id == second.id
        assert replay.config_snapshot['budgets']['behavior']['model_retries'] == 0
        personal = personal_defaults(db, owner, tenant.id)
        assert personal['settings']['budgets'] == {} and 'model_retries' not in personal['settings']['behavior']
        assert personal['runtime_defaults']['behavior']['model_retries'] == 3


def test_agent_overrides_and_space_owned_timeout_retry():
    policy = {'defaults': runtime_policy.baseline()}
    policy['defaults']['budgets']['max_rounds'] = 18
    assert runtime_policy.resolve({'compaction_threshold_percent': 70}, policy)['compaction_threshold_percent'] == 70
    del policy['defaults']['budgets']['compaction_threshold_percent']
    assert runtime_policy.resolve({}, policy)['compaction_threshold_percent'] == 80
    assert runtime_policy.resolve({}, policy)['max_rounds'] == 18
    assert runtime_policy.resolve({'max_rounds': 30}, policy)['max_rounds'] == 30
    result = runtime_policy.resolve({'model_timeout_seconds': 900, 'behavior': {'model_retries': 5}}, policy)
    assert result['model_timeout_seconds'] == 60 and result['behavior']['model_retries'] == 2


def test_space_api_complete_document_and_platform_endpoint_removed(database):
    owner, tenant, _, _, _ = stack(database)
    def sessions():
        with database() as db: yield db
    app.dependency_overrides[get_database_session] = sessions
    app.dependency_overrides[get_principal] = lambda: owner
    client = TestClient(app)
    path = f'/api/v1/tenants/{tenant.id}/runtime-settings'
    try:
        assert client.get('/api/v1/platform/runtime-settings').status_code == 404
        current = client.get(path).json()
        body = {'defaults': current['defaults'], 'expected_version': current['version']}
        assert client.put(path, json=dict(body, hard_limits={})).status_code == 422
        assert client.put(path, json={'overrides': {}, 'expected_version': 1}).status_code == 422
        assert client.put(path, json=body).status_code == 200
        assert client.put(path, json=body).status_code == 409
        assert client.put(path, json={**body, 'expected_version': True}).status_code == 422
    finally:
        client.close(); app.dependency_overrides.clear()


def test_platform_admin_role_does_not_grant_space_settings_access(database):
    from nexus_platform.identity.service import resolve_user
    owner, tenant, _, _, _ = stack(database)
    outsider = Principal('platform-only', 'test')
    with database() as db, db.begin():
        resolve_user(db, outsider).is_platform_admin = True
    with database() as db, pytest.raises((Forbidden, NotFound)):
        space_settings.load(db, outsider, tenant.id)


@pytest.mark.parametrize('value', [ {'context_window_k': 10}, {'model_timeout_seconds': 30},
    {'max_errors': 3}, {'max_model_attempts': 10}, {'behavior': {'model_retries': 0}},
    {'behavior': {'summary_timeout_seconds': 30}} ])
def test_agent_rejects_removed_and_space_owned_settings(value):
    from nexus_platform.agents.generation import validate_runtime_overrides
    with pytest.raises(ValueError): validate_runtime_overrides(value)


def test_published_retired_fields_are_projected_before_real_api_submission_and_execution(database):
    """Reproduce empty_retries in immutable published JSON without restoring its old semantics."""
    from copy import deepcopy
    from uuid import UUID
    from nexus_platform.persistence.models import AgentVersionRecord
    from nexus_core.native import NativePolicy
    owner, tenant, session, first, _ = stack(database)
    run_once(database, 'worker', model_factory=lambda _: FakeModel([[ModelChunk('text', text='initial')]]))
    with database() as db, db.begin():
        version = db.get(AgentVersionRecord, session.agent_version_id)
        version.budgets = {**version.budgets, 'context_window_k': 1, 'model_timeout_seconds': 9999,
            'max_errors': 99, 'max_context_chars': 1000,
            'behavior': {'empty_retries': 4, 'summary_timeout_seconds': 1, 'summarize_context': False,
                         'compact_budget_version': 1, 'tool_output_inline_limit': 500, 'model_retries': 5,
                         'working_memory': False, 'tool_access': 'strict'}}
        original, original_hash = deepcopy(version.budgets), version.content_hash
    def sessions():
        with database() as db: yield db
    app.dependency_overrides[get_database_session] = sessions
    app.dependency_overrides[get_principal] = lambda: owner
    client = TestClient(app)
    try:
        response = client.post(f'/api/v1/tenants/{tenant.id}/sessions/{session.id}/runs',
            json={'message': 'continue'}, headers={'Idempotency-Key': 'published-projection'})
        assert response.status_code == 202, response.text
        run_id = UUID(response.json()['id'])
    finally:
        client.close(); app.dependency_overrides.clear()
    with database() as db:
        row = db.get(RunRecord, run_id)
        frozen = row.config_snapshot['budgets']
        assert frozen['behavior'] == {'working_memory': False, 'tool_access': 'strict', 'model_retries': 2}
        assert frozen['model_timeout_seconds'] == 60 and 'context_window_k' not in frozen
        assert not {'max_errors', 'max_context_chars'} & frozen.keys()
        assert NativePolicy(**frozen['behavior']).working_memory is False
        published = db.get(AgentVersionRecord, session.agent_version_id)
        assert published.budgets == original and published.content_hash == original_hash
    seen = []
    def model(context):
        seen.append(context.budgets)
        return FakeModel([[ModelChunk('text', text='continued')]])
    run_once(database, 'worker', model_factory=model)
    with database() as db:
        assert db.get(RunRecord, run_id).status == 'completed'
    assert seen[0]['max_context_tokens'] == 200000  # model capacity, not the removed agent override


@pytest.mark.parametrize('invalid', [ {'behavior': ['private-invalid-marker']},
    {'behavior': {'enabled_tools': 'private-invalid-marker'}}, {'max_rounds': 'private-invalid-marker'} ])
def test_invalid_current_published_settings_return_api_422_without_partial_submission(database, invalid):
    from sqlalchemy import func
    from nexus_platform.persistence.models import AgentVersionRecord, MessageRecord, OutboxRecord, RunEventRecord
    owner, tenant, session, _, _ = stack(database)
    tables = (RunRecord, MessageRecord, OutboxRecord, RunEventRecord)
    with database() as db, db.begin():
        published = db.get(AgentVersionRecord, session.agent_version_id)
        published.budgets = {**published.budgets, **invalid}
        before = [db.scalar(select(func.count()).select_from(table)) for table in tables]
    def sessions():
        with database() as db: yield db
    app.dependency_overrides[get_database_session] = sessions
    app.dependency_overrides[get_principal] = lambda: owner
    client = TestClient(app)
    try:
        response = client.post(f'/api/v1/tenants/{tenant.id}/sessions/{session.id}/runs',
            json={'message': 'continue'}, headers={'Idempotency-Key': 'invalid-published'})
        assert response.status_code == 422, response.text
        assert response.json()['error']['code'] == 'invalid_configuration'
        assert 'private-invalid-marker' not in response.text
    finally:
        client.close(); app.dependency_overrides.clear()
    with database() as db:
        assert [db.scalar(select(func.count()).select_from(table)) for table in tables] == before

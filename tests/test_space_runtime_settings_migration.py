"""A new empty space-default table inherits baseline policy without changing existing Run snapshots."""
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from nexus_core.platform import Principal, new_id
from nexus_platform.persistence.models import AgentRecord, RunRecord, SessionRecord
from nexus_platform.runs import space_settings, runtime_policy


def _seed_pre_cutover_stack(engine, *, draft_budgets=None, published_budgets=None, run_snapshot=None):
    """Insert a minimal pre-a1b2c3d4e5f7 owner/tenant/model/agent/session/run using reflected tables."""
    now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
    owner = Principal('native-owner', 'test')
    user_id = new_id()
    tenant_id = new_id()
    profile_id = new_id()
    model_version_id = new_id()
    agent_id = new_id()
    agent_version_id = new_id()
    session_id = new_id()
    run_id = new_id()

    draft_budgets = dict(draft_budgets or {'max_tokens': 100000})
    published_budgets = dict(published_budgets or draft_budgets)
    snapshot = dict(run_snapshot or {
        'agent_version_id': str(agent_version_id),
        'model_profile_version_id': str(model_version_id),
        'budgets': {'max_tokens': 100000, 'max_rounds': 12, 'behavior': {'model_retries': 2}},
    })

    metadata = sa.MetaData()
    table = lambda name: sa.Table(name, metadata, autoload_with=engine)

    with engine.begin() as conn:
        conn.execute(table('users').insert().values(
            id=user_id.hex, display_name=owner.id, status='active',
            must_change_password=False, preferences={}, is_platform_admin=False, created_at=now,
        ))
        conn.execute(table('user_identities').insert().values(
            id=new_id().hex, user_id=user_id.hex, provider=owner.issuer, scope=owner.scope,
            external_id=owner.id, created_at=now,
        ))
        conn.execute(table('tenants').insert().values(
            id=tenant_id.hex, name='Native', kind='enterprise', status='active',
            created_by=user_id.hex, created_at=now, updated_at=now,
        ))
        conn.execute(table('tenant_memberships').insert().values(
            tenant_id=tenant_id.hex, user_id=user_id.hex, role='owner', status='active',
            source='manual', joined_at=now,
        ))
        conn.execute(table('model_profiles').insert().values(
            id=profile_id.hex, tenant_id=tenant_id.hex, name='model', provider='test',
            model_type='chat', current_version_id=model_version_id.hex,
            created_by=user_id.hex, created_at=now,
        ))
        conn.execute(table('model_profile_versions').insert().values(
            id=model_version_id.hex, profile_id=profile_id.hex, tenant_id=tenant_id.hex,
            version=1, model_name='fake', options={'context_window_k': 200},
            credential_reference_id=None, content_hash='mv1', created_at=now,
        ))
        conn.execute(table('agents').insert().values(
            id=agent_id.hex, tenant_id=tenant_id.hex, name='Native', description='',
            status='published', ownership='personal', draft_runtime_type='native',
            draft_instructions='Use only authorized tools.',
            draft_model_profile_version_id=model_version_id.hex,
            draft_budgets=draft_budgets, published_version_id=agent_version_id.hex,
            version_counter=1, created_by=user_id.hex, created_at=now, updated_at=now,
        ))
        conn.execute(table('agent_versions').insert().values(
            id=agent_version_id.hex, agent_id=agent_id.hex, tenant_id=tenant_id.hex,
            version=1, name='Native', description='', runtime_type='native',
            instructions='Use only authorized tools.',
            model_profile_version_id=model_version_id.hex,
            budgets=published_budgets, content_hash='av1',
            created_by=user_id.hex, published_at=now,
        ))
        conn.execute(table('sessions').insert().values(
            id=session_id.hex, tenant_id=tenant_id.hex, owner_user_id=user_id.hex,
            agent_version_id=agent_version_id.hex, runtime_type='native', title='',
            status='active', watermark=0, created_at=now, updated_at=now,
        ))
        conn.execute(table('runs').insert().values(
            id=run_id.hex, tenant_id=tenant_id.hex, session_id=session_id.hex,
            principal_id=user_id.hex, status='queued', idempotency_key='first',
            request_hash='req1', config_snapshot=snapshot, attempt=0,
            error_details={}, created_at=now,
        ))
    return owner, tenant_id, agent_id, session_id, run_id, snapshot


def test_space_runtime_migration_populated_repeat_and_roundtrip(tmp_path):
    url = 'sqlite:///' + str(tmp_path / 'space-settings.db')
    config = Config('alembic.ini')
    config.attributes['database_url'] = url
    command.upgrade(config, 'b8e4f601923a')
    engine = create_engine(url)
    owner, tenant_id, _, _, run_id, snapshot = _seed_pre_cutover_stack(engine)
    command.downgrade(config, 'a7d3e5f80912')
    assert 'tenant_runtime_settings' not in inspect(engine).get_table_names()
    command.upgrade(config, 'c9f508172b4d')
    assert 'tenant_runtime_settings' in inspect(engine).get_table_names()
    command.downgrade(config, 'a7d3e5f80912')
    assert 'tenant_runtime_settings' not in inspect(engine).get_table_names()
    command.upgrade(config, 'head')
    command.upgrade(config, 'head')
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    with factory() as db:
        assert space_settings.load(db, owner, tenant_id)['version'] == 1
        assert db.get(RunRecord, run_id).config_snapshot['budgets'] == snapshot['budgets']
        db.rollback()
        result = space_settings.save(db, owner, tenant_id,
            {**runtime_policy.baseline(), 'behavior': {'model_retries': 4}}, 1)
        assert result['version'] == 2
    engine.dispose()


def test_populated_cutover_cleans_config_and_never_inherits_platform_values(tmp_path):
    url = 'sqlite:///' + str(tmp_path / 'runtime-cutover.db')
    config = Config('alembic.ini')
    config.attributes['database_url'] = url
    command.upgrade(config, 'b8e4f601923a')
    engine = create_engine(url)
    old_budgets = {
        'max_rounds': 7,
        'context_window_k': 10,
        'behavior': {'working_memory': False, 'compact_budget_version': 1},
    }
    owner, tenant_id, agent_id, session_id, _, _ = _seed_pre_cutover_stack(
        engine, draft_budgets=old_budgets, published_budgets=old_budgets,
    )
    metadata = sa.MetaData()
    settings = sa.Table('tenant_runtime_settings', metadata, autoload_with=engine)
    platform = sa.Table('global_runtime_settings', metadata, autoload_with=engine)
    with engine.begin() as db:
        db.execute(platform.insert().values(
            id=1, version=1,
            defaults={'budgets': {'max_output_tokens': 9999}},
            hard_limits={'max_rounds': 1},
        ))
        db.execute(settings.insert().values(
            tenant_id=tenant_id.hex, version=1,
            overrides={'budgets': {'max_rounds': 19}, 'behavior': {'summary_timeout_seconds': 45}},
        ))
    command.upgrade(config, 'head')
    command.upgrade(config, 'head')
    assert 'global_runtime_settings' not in inspect(engine).get_table_names()
    assert {c['name'] for c in inspect(engine).get_columns('tenant_runtime_settings')} == {
        'tenant_id', 'version', 'defaults',
    }
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    with factory() as db:
        policy = space_settings.load(db, owner, tenant_id)
        assert policy['defaults']['budgets']['max_rounds'] == 19
        assert policy['defaults']['budgets']['max_output_tokens'] == 2048
        agent = db.get(AgentRecord, agent_id)
        assert agent.budgets == {'max_rounds': 7, 'behavior': {'working_memory': False}}
        assert db.get(SessionRecord, session_id).agent_id == agent_id
    engine.dispose()

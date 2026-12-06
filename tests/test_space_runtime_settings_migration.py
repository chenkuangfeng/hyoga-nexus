"""A new empty space-default table inherits global policy without changing existing Run snapshots."""
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from nexus_platform.persistence.models import RunRecord
from nexus_platform.runs import space_settings, runtime_policy
from test_native_runtime import stack


def test_space_runtime_migration_populated_repeat_and_roundtrip(tmp_path):
    url = 'sqlite:///' + str(tmp_path / 'space-settings.db')
    config = Config('alembic.ini')
    config.attributes['database_url'] = url
    command.upgrade(config, 'head')
    engine = create_engine(url)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    owner, tenant, _, run, _ = stack(factory)
    with factory() as db:
        snapshot = dict(db.get(RunRecord, run.id).config_snapshot)
    command.downgrade(config, 'a7d3e5f80912')
    assert 'tenant_runtime_settings' not in inspect(engine).get_table_names()
    command.upgrade(config, 'head')
    command.upgrade(config, 'head')
    with factory() as db:
        assert space_settings.load(db, owner, tenant.id)['version'] == 1
        assert db.get(RunRecord, run.id).config_snapshot == snapshot
        db.rollback()
        result = space_settings.save(db, owner, tenant.id,
            {**runtime_policy.baseline(), 'behavior': {'model_retries': 4}}, 1)
        assert result['version'] == 2
    engine.dispose()


def test_populated_cutover_cleans_config_and_never_inherits_platform_values(tmp_path):
    import sqlalchemy as sa
    from nexus_platform.persistence.models import AgentVersionRecord, AgentRecord, ModelProfileVersionRecord
    url = 'sqlite:///' + str(tmp_path / 'runtime-cutover.db')
    config = Config('alembic.ini'); config.attributes['database_url'] = url
    command.upgrade(config, 'head')
    engine = create_engine(url)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    owner, tenant, session, run, _ = stack(factory)
    tenant_id, version_id = tenant.id, session.agent_version_id
    command.downgrade(config, 'b8e4f601923a')
    metadata = sa.MetaData()
    settings = sa.Table('tenant_runtime_settings', metadata, autoload_with=engine)
    platform = sa.Table('global_runtime_settings', metadata, autoload_with=engine)
    versions = sa.Table('agent_versions', metadata, autoload_with=engine)
    agents = sa.Table('agents', metadata, autoload_with=engine)
    with engine.begin() as db:
        db.execute(platform.insert().values(id=1, version=1,
            defaults={'budgets': {'max_output_tokens': 9999}}, hard_limits={'max_rounds': 1}))
        db.execute(settings.update().values(overrides={'budgets': {'max_rounds': 19},
                                                     'behavior': {'summary_timeout_seconds': 45}}))
        old_budgets = {'max_rounds': 7, 'context_window_k': 10, 'behavior': {'working_memory': False, 'compact_budget_version': 1}}
        original_hash = db.scalar(sa.select(versions.c.content_hash))
        db.execute(versions.update().values(budgets=old_budgets))
        db.execute(agents.update().values(draft_budgets=old_budgets))
    command.upgrade(config, 'head'); command.upgrade(config, 'head')
    assert 'global_runtime_settings' not in inspect(engine).get_table_names()
    assert {c['name'] for c in inspect(engine).get_columns('tenant_runtime_settings')} == {'tenant_id', 'version', 'defaults'}
    with factory() as db:
        policy = space_settings.load(db, owner, tenant_id)
        assert policy['defaults']['budgets']['max_rounds'] == 19
        assert policy['defaults']['budgets']['max_output_tokens'] == 2048
        row = db.get(AgentVersionRecord, version_id)
        assert row.budgets == old_budgets and row.content_hash == original_hash
        agent = db.get(AgentRecord, row.agent_id)
        assert agent.draft_budgets == {'max_rounds': 7, 'behavior': {'working_memory': False}}
    engine.dispose()

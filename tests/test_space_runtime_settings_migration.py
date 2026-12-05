"""A new empty space-default table inherits global policy without changing existing Run snapshots."""
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from nexus_platform.persistence.models import RunRecord
from nexus_platform.runs import space_settings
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
        assert space_settings.load(db, owner, tenant.id)['version'] == 0
        assert db.get(RunRecord, run.id).config_snapshot == snapshot
        db.rollback()
        result = space_settings.save(db, owner, tenant.id,
            {'budgets': {}, 'behavior': {'summary_timeout_seconds': 45}}, 0)
        assert result['version'] == 1
    engine.dispose()

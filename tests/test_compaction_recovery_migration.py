"""Existing summaries survive upgrade; recovery storage round-trips without touching real databases."""
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from nexus_core.platform import utc_now, new_id
from test_native_runtime import stack


def test_populated_summary_upgrade_repeat_and_downgrade(tmp_path):
    url = 'sqlite:///' + str(tmp_path / 'compaction.db')
    config = Config('alembic.ini')
    config.attributes['database_url'] = url
    command.upgrade(config, 'head')
    engine = create_engine(url)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    _, tenant, session, run, _ = stack(factory)
    command.downgrade(config, '96ea04c3fb52')
    with engine.begin() as db:
        db.execute(text('INSERT INTO context_summaries '
            '(id,session_id,tenant_id,source_run_id,through_sequence,content,created_at) '
            'VALUES (:id,:session,:tenant,:run,1,:content,:created)'),
            {'id': new_id().hex, 'session': session.id.hex, 'tenant': tenant.id.hex,
             'run': run.id.hex, 'content': 'original summary', 'created': utc_now()})
    command.upgrade(config, 'head')
    command.upgrade(config, 'head')
    with engine.connect() as db:
        assert db.execute(text('SELECT content FROM context_summaries')).scalar_one() == 'original summary'
        assert db.execute(text('SELECT summary_metadata FROM context_summaries')).scalar_one() == '{}'
        assert db.execute(text('SELECT count(*) FROM context_compaction_states')).scalar_one() == 0
    command.downgrade(config, '96ea04c3fb52')
    command.upgrade(config, 'head')
    with engine.connect() as db:
        assert db.execute(text('SELECT content FROM context_summaries')).scalar_one() == 'original summary'
    engine.dispose()

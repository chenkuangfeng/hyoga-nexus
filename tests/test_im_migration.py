"""空库、既有渠道、重复升级与回滚的真实 SQLite 迁移。"""
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text


def test_im_upgrade_preserves_channel_and_repeats(tmp_path):
    config = Config('alembic.ini')
    url = 'sqlite:///' + str(tmp_path / 'im.db')
    config.attributes['database_url'] = url
    command.upgrade(config, 'ca119e237b45')
    engine = create_engine(url)
    with engine.begin() as db:
        db.execute(text("INSERT INTO users(id,display_name,status,created_at,is_platform_admin) VALUES (:id,'IM user','active',CURRENT_TIMESTAMP,0)"), {'id': 'a'*32})
        db.execute(text("INSERT INTO tenants(id,name,kind,status,created_by,created_at,updated_at) VALUES (:id,'IM tenant','enterprise','active',:id,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"), {'id': 'a'*32})
        db.execute(text("INSERT INTO agents(id,tenant_id,name,description,status,ownership,draft_runtime_type,draft_instructions,draft_budgets,version_counter,created_by,created_at,updated_at) VALUES (:id,:id,'IM agent','','draft','personal','native','','{}',0,:id,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"), {'id': 'a'*32})
        db.execute(text("INSERT INTO agent_channels(id,tenant_id,agent_id,kind,name,owner_user_id,status,created_at,updated_at) VALUES (:id,:id,:id,'wechat','legacy',:id,'binding',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"), {'id': 'a'*32})
        db.execute(text("INSERT INTO channel_messages(channel_id,message_id,received_at) VALUES (:id,'old-message',CURRENT_TIMESTAMP)"), {'id': 'a'*32})
    command.upgrade(config, '74ce82a1d930')
    command.upgrade(config, '74ce82a1d930')
    with engine.connect() as db:
        assert db.execute(text('SELECT count(*) FROM users')).scalar() == 1
        assert db.execute(text('SELECT personal_binding FROM agent_channels')).scalar() == 1
        assert db.execute(text('SELECT processed FROM channel_messages')).scalar() == 1
        assert db.execute(text('PRAGMA foreign_key_check')).all() == []
        columns = {r[1] for r in db.execute(text('PRAGMA table_info(agent_channels)'))}
        assert {'personal_binding', 'claim_expires_at', 'claim_attempts'} <= columns
        assert 'processing_until' in {r[1] for r in db.execute(text('PRAGMA table_info(channel_messages)'))}
    command.downgrade(config, 'ca119e237b45')
    command.upgrade(config, 'head')
    command.upgrade(config, 'head')
    with engine.connect() as db:
        assert db.execute(text('SELECT count(*) FROM users')).scalar() == 1
        assert db.execute(text('SELECT status FROM agents')).scalar() == 'active'
        assert db.execute(text('SELECT personal_binding FROM agent_channels')).scalar() == 1
        assert db.execute(text('SELECT processed FROM channel_messages')).scalar() == 1
        assert db.execute(text('PRAGMA foreign_key_check')).all() == []
    engine.dispose()

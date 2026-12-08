"""Provenance migration retains populated pre-change data and is safe to reapply."""
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from nexus_core.platform import new_id, utc_now


def test_context_migration_populated_upgrade_and_repeat(tmp_path):
    url = 'sqlite:///' + str(tmp_path / 'context.db')
    config = Config('alembic.ini')
    config.attributes['database_url'] = url
    command.upgrade(config, 'f2c4a6b8d0e1')
    engine = create_engine(url)
    user_id, tenant_id, mp_id, mpv_id, agent_id, av_id, session_id, run_id = (new_id().hex for _ in range(8))
    now = utc_now()
    with engine.begin() as db:
        db.execute(text(
            "INSERT INTO users (id, display_name, status, must_change_password, preferences, is_platform_admin, created_at) "
            "VALUES (:u, 'Owner', 'active', 0, '{}', 0, :now)"
        ), {'u': user_id, 'now': now})
        db.execute(text(
            "INSERT INTO tenants (id, name, kind, status, created_by, created_at, updated_at) "
            "VALUES (:t, 'Acme', 'enterprise', 'active', :u, :now, :now)"
        ), {'t': tenant_id, 'u': user_id, 'now': now})
        db.execute(text(
            "INSERT INTO model_profiles (id, tenant_id, name, provider, model_type, created_by, created_at) "
            "VALUES (:mp, :t, 'Default', 'openai', 'chat', :u, :now)"
        ), {'mp': mp_id, 't': tenant_id, 'u': user_id, 'now': now})
        db.execute(text(
            "INSERT INTO model_profile_versions (id, profile_id, tenant_id, version, model_name, options, content_hash, created_at) "
            "VALUES (:mpv, :mp, :t, 1, 'gpt-4o', '{}', 'h', :now)"
        ), {'mpv': mpv_id, 'mp': mp_id, 't': tenant_id, 'now': now})
        db.execute(text(
            "INSERT INTO agents (id, tenant_id, name, description, status, ownership, created_by, "
            "version_counter, draft_runtime_type, draft_instructions, draft_budgets, created_at, updated_at) "
            "VALUES (:a, :t, 'Bot', '', 'published', 'personal', :u, 1, 'native', '', '{}', :now, :now)"
        ), {'a': agent_id, 't': tenant_id, 'u': user_id, 'now': now})
        db.execute(text(
            "INSERT INTO agent_versions (id, agent_id, tenant_id, version, name, description, runtime_type, instructions, "
            "model_profile_version_id, budgets, content_hash, created_by, published_at) "
            "VALUES (:av, :a, :t, 1, 'Bot', '', 'native', '', :mpv, '{}', 'h', :u, :now)"
        ), {'av': av_id, 'a': agent_id, 't': tenant_id, 'mpv': mpv_id, 'u': user_id, 'now': now})
        db.execute(text(
            "INSERT INTO sessions (id, tenant_id, owner_user_id, agent_version_id, runtime_type, title, status, watermark, created_at, updated_at) "
            "VALUES (:s, :t, :u, :av, 'native', 'S', 'active', 0, :now, :now)"
        ), {'s': session_id, 't': tenant_id, 'u': user_id, 'av': av_id, 'now': now})
        db.execute(text(
            "INSERT INTO runs (id, tenant_id, session_id, principal_id, idempotency_key, request_hash, status, attempt, config_snapshot, created_at) "
            "VALUES (:r, :t, :s, :u, 'k1', 'h', 'completed', 1, '{}', :now)"
        ), {'r': run_id, 't': tenant_id, 's': session_id, 'u': user_id, 'now': now})
        db.execute(text(
            "INSERT INTO session_memory_snapshots (session_id, tenant_id, owner_user_id, index_text, version_key, created_at) "
            "VALUES (:s, :t, :u, 'legacy', :vk, :now)"
        ), {'s': session_id, 't': tenant_id, 'u': user_id, 'vk': 'a' * 64, 'now': now})
    engine.dispose()
    command.upgrade(config, 'head')
    command.upgrade(config, 'head')
    with engine.connect() as db:
        assert db.execute(text('select index_text from session_memory_snapshots')).scalar_one() == 'legacy'
        assert db.execute(text('select context_dependencies from session_memory_snapshots')).scalar_one() is None
        assert db.execute(text('select count(*) from runs')).scalar_one() == 1
        assert 'run_context_blocks' in inspect(db).get_table_names()
        assert '"schema_version": 0' in db.execute(text('select context_manifest from runs')).scalar_one()
    engine.dispose()

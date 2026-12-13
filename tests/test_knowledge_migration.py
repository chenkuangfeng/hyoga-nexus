"""Knowledge tables migration round trip (openspec 2026-11-06-knowledge-base K1.3)."""
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

TABLES = {'knowledge_bases', 'knowledge_documents', 'knowledge_document_versions', 'knowledge_chunks',
          'knowledge_jobs', 'knowledge_folders', 'vector_stores', 'storage_backends'}


def test_knowledge_tables_round_trip_on_sqlite(tmp_path):
    url = 'sqlite:///' + str(tmp_path / 'knowledge.db')
    config = Config('alembic.ini')
    config.attributes['database_url'] = url
    command.upgrade(config, '9a3b5c7d9e1f')
    engine = create_engine(url)
    assert TABLES <= set(inspect(engine).get_table_names())
    unique_names = next(index for index in inspect(engine).get_indexes('knowledge_documents')
                        if index['name'] == 'uq_knowledge_documents_name')
    assert unique_names['column_names'] == ['kb_id', 'folder_path', 'filename']
    command.downgrade(config, 'b7c6d5e4f3a2')
    assert not TABLES & set(inspect(engine).get_table_names())
    assert 'memory_fts' in set(inspect(engine).get_table_names())
    command.upgrade(config, 'head')


def test_graph_tables_round_trip_on_sqlite(tmp_path):
    url = 'sqlite:///' + str(tmp_path / 'graph.db')
    config = Config('alembic.ini')
    config.attributes['database_url'] = url
    command.upgrade(config, '9a3b5c7d9e1f')
    engine = create_engine(url)
    graph = {'graph_stores', 'knowledge_graph_builds', 'knowledge_graph_entities', 'knowledge_graph_relations',
             'knowledge_graph_communities', 'knowledge_graph_extractions'}
    assert graph <= set(inspect(engine).get_table_names())
    command.downgrade(config, 'c8d9e0f1a2b3')
    assert not graph & set(inspect(engine).get_table_names())
    assert 'knowledge_bases' in set(inspect(engine).get_table_names())
    command.upgrade(config, 'head')


def test_faq_table_round_trip_on_sqlite(tmp_path):
    url = 'sqlite:///' + str(tmp_path / 'faq.db')
    config = Config('alembic.ini')
    config.attributes['database_url'] = url
    command.upgrade(config, '9a3b5c7d9e1f')
    engine = create_engine(url)
    assert 'knowledge_faq_entries' in set(inspect(engine).get_table_names())
    command.downgrade(config, 'd1e2f3a4b5c6')
    assert 'knowledge_faq_entries' not in set(inspect(engine).get_table_names())
    command.upgrade(config, 'head')


def test_chunk_parent_columns_round_trip_on_sqlite(tmp_path):
    url = 'sqlite:///' + str(tmp_path / 'chunks.db')
    config = Config('alembic.ini')
    config.attributes['database_url'] = url
    command.upgrade(config, '9a3b5c7d9e1f')
    engine = create_engine(url)
    assert {'parent_id', 'indexed'} <= {c['name'] for c in inspect(engine).get_columns('knowledge_chunks')}
    command.downgrade(config, 'e2f3a4b5c6d7')
    assert 'parent_id' not in {c['name'] for c in inspect(engine).get_columns('knowledge_chunks')}
    command.upgrade(config, 'head')


def test_organization_columns_round_trip_on_sqlite(tmp_path):
    url = 'sqlite:///' + str(tmp_path / 'org.db')
    config = Config('alembic.ini')
    config.attributes['database_url'] = url
    command.upgrade(config, '9a3b5c7d9e1f')
    engine = create_engine(url)
    columns = {c['name'] for c in inspect(engine).get_columns('knowledge_documents')}
    assert {'tag_ids', 'folder_path', 'custom_metadata'} <= columns and 'knowledge_tags' in inspect(engine).get_table_names()
    command.downgrade(config, 'f3a4b5c6d7e8')
    assert 'knowledge_tags' not in inspect(engine).get_table_names()
    assert 'folder_path' not in {c['name'] for c in inspect(engine).get_columns('knowledge_documents')}
    command.upgrade(config, 'head')


def test_enrichment_columns_and_job_kind_round_trip_on_sqlite(tmp_path):
    from sqlalchemy import text
    url = 'sqlite:///' + str(tmp_path / 'enrich.db')
    config = Config('alembic.ini')
    config.attributes['database_url'] = url
    command.upgrade(config, '9a3b5c7d9e1f')
    engine = create_engine(url)
    assert 'summary' in {c['name'] for c in inspect(engine).get_columns('knowledge_document_versions')}
    assert 'questions' in {c['name'] for c in inspect(engine).get_columns('knowledge_chunks')}
    with engine.connect() as connection:
        sql = connection.execute(text("SELECT sql FROM sqlite_master WHERE name='knowledge_jobs'")).scalar()
    assert "'enrich'" in sql
    command.downgrade(config, 'a4b5c6d7e8f9')
    with engine.connect() as connection:
        sql = connection.execute(text("SELECT sql FROM sqlite_master WHERE name='knowledge_jobs'")).scalar()
    assert "'enrich'" not in sql
    command.upgrade(config, 'head')


def test_folder_migration_preserves_existing_document_paths(tmp_path):
    from sqlalchemy import text

    from nexus_core.platform import new_id, utc_now

    config = Config('alembic.ini')
    url = 'sqlite:///' + str(tmp_path / 'existing-folders.db')
    config.attributes['database_url'] = url
    command.upgrade(config, 'a03b51d982ef')
    engine = create_engine(url)
    user_id, tenant_id, kb_id, doc_id, now = new_id().hex, new_id().hex, new_id().hex, new_id().hex, utc_now()
    with engine.begin() as db:
        db.execute(text(
            "INSERT INTO users (id, display_name, status, must_change_password, preferences, is_platform_admin, created_at) "
            "VALUES (:u, 'Owner', 'active', 0, '{}', 0, :now)"
        ), {'u': user_id, 'now': now})
        db.execute(text(
            "INSERT INTO tenants (id, name, kind, status, created_by, created_at, updated_at) "
            "VALUES (:t, 'Existing folder data', 'enterprise', 'active', :u, :now, :now)"
        ), {'t': tenant_id, 'u': user_id, 'now': now})
        db.execute(text(
            "INSERT INTO knowledge_bases (id, tenant_id, name, description, kb_type, ownership, visibility, "
            "indexing, chunk_size, chunk_overlap, settings, status, pinned, created_by, created_at, updated_at) "
            "VALUES (:kb, :t, 'Existing KB', '', 'document', 'personal', 'private', '{}', 800, 120, '{}', 'active', 0, :u, :now, :now)"
        ), {'kb': kb_id, 't': tenant_id, 'u': user_id, 'now': now})
        db.execute(text(
            "INSERT INTO knowledge_documents (id, tenant_id, kb_id, filename, status, tag_ids, folder_path, "
            "custom_metadata, created_by, created_at, updated_at) "
            "VALUES (:d, :t, :kb, 'existing.txt', 'active', '[]', '资料/既有目录', '{}', :u, :now, :now)"
        ), {'d': doc_id, 't': tenant_id, 'kb': kb_id, 'u': user_id, 'now': now})
    command.upgrade(config, '9a3b5c7d9e1f')
    with engine.connect() as db:
        assert db.execute(text('SELECT folder_path FROM knowledge_documents WHERE id = :d'), {'d': doc_id}).scalar_one() == '资料/既有目录'
    command.downgrade(config, 'a03b51d982ef')
    with engine.connect() as db:
        assert db.execute(text('SELECT folder_path FROM knowledge_documents WHERE id = :d'), {'d': doc_id}).scalar_one() == '资料/既有目录'
    command.upgrade(config, 'head')
    with engine.connect() as db:
        assert db.execute(text('SELECT folder_path FROM knowledge_documents WHERE id = :d'), {'d': doc_id}).scalar_one() == '资料/既有目录'


def test_chunk_edit_and_transfer_schema_round_trip_on_sqlite(tmp_path):
    url = 'sqlite:///' + str(tmp_path / 'chunk-edits.db')
    config = Config('alembic.ini')
    config.attributes['database_url'] = url
    command.upgrade(config, 'f3b5d7e9a1c2')
    command.upgrade(config, 'head')
    engine = create_engine(url)

    document_columns = {column['name'] for column in inspect(engine).get_columns('knowledge_documents')}
    chunk_columns = {column['name'] for column in inspect(engine).get_columns('knowledge_chunks')}
    assert 'source_type' in document_columns
    assert {'source_content', 'content_revision', 'index_status', 'last_editor_id', 'is_enabled'} <= chunk_columns
    assert {'knowledge_chunk_revisions', 'knowledge_transfer_tasks'} <= set(inspect(engine).get_table_names())

    command.downgrade(config, 'f3b5d7e9a1c2')
    assert 'source_type' not in {column['name'] for column in inspect(engine).get_columns('knowledge_documents')}
    assert not {'source_content', 'content_revision', 'index_status', 'last_editor_id',
                'is_enabled'} & {column['name'] for column in inspect(engine).get_columns('knowledge_chunks')}
    assert not {'knowledge_chunk_revisions', 'knowledge_transfer_tasks'} & set(inspect(engine).get_table_names())


def test_background_jobs_schema_round_trip_on_sqlite(tmp_path):
    url = 'sqlite:///' + str(tmp_path / 'background-jobs.db')
    config = Config('alembic.ini')
    config.attributes['database_url'] = url
    command.upgrade(config, 'a8c9d0e1f2b3')
    engine = create_engine(url)
    assert 'background_jobs' not in inspect(engine).get_table_names()

    command.upgrade(config, 'head')
    columns = {column['name'] for column in inspect(engine).get_columns('background_jobs')}
    assert {'tenant_id', 'kind', 'lane', 'dedupe_key', 'state', 'payload', 'run_at', 'attempts', 'lease_owner',
            'lease_until', 'heartbeat_at', 'cancellation_requested_at', 'resource_kind', 'resource_id'} <= columns
    assert 'uq_background_jobs_active_dedupe' in {index['name'] for index in inspect(engine).get_indexes('background_jobs')}

    command.downgrade(config, 'a8c9d0e1f2b3')
    assert 'background_jobs' not in inspect(engine).get_table_names()
    command.upgrade(config, 'head')


def test_graph_batch_cache_schema_round_trip_on_sqlite(tmp_path):
    url = 'sqlite:///' + str(tmp_path / 'graph-batches.db')
    config = Config('alembic.ini')
    config.attributes['database_url'] = url
    command.upgrade(config, 'b9d0e1f2a3c4')
    engine = create_engine(url)
    tables = set(inspect(engine).get_table_names())
    assert 'knowledge_graph_build_batches' not in tables
    assert 'knowledge_graph_batch_cache' not in tables
    assert 'content_hash' not in {column['name'] for column in inspect(engine).get_columns('knowledge_chunks')}

    command.upgrade(config, 'head')
    engine.dispose()
    engine = create_engine(url)
    tables = set(inspect(engine).get_table_names())
    assert {'knowledge_graph_build_batches', 'knowledge_graph_batch_cache'} <= tables
    chunk_columns = {column['name']: column for column in inspect(engine).get_columns('knowledge_chunks')}
    assert chunk_columns['content_hash']['nullable'] is False

    command.downgrade(config, 'b9d0e1f2a3c4')
    engine.dispose()
    engine = create_engine(url)
    tables = set(inspect(engine).get_table_names())
    assert 'knowledge_graph_build_batches' not in tables
    assert 'knowledge_graph_batch_cache' not in tables
    assert 'content_hash' not in {column['name'] for column in inspect(engine).get_columns('knowledge_chunks')}
    command.upgrade(config, 'head')

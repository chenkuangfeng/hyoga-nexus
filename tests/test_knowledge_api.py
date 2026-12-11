"""Knowledge HTTP API on SQLite (openspec 2026-11-06-knowledge-base K1 API)."""
import asyncio
import io
import zipfile

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from nexus_api.dependencies.platform import get_database_session, get_principal
from nexus_api.main import app
from nexus_core.platform import Principal, utc_now
from nexus_platform.identity.service import resolve_user
from nexus_platform.knowledge import jobs
from nexus_platform.persistence.models import MembershipRecord, VectorStoreRecord
from nexus_platform.tenants.service import create_tenant
from nexus_knowledge.index.qdrant import QdrantVectorIndex

from test_platform import database  # noqa: F401 (pytest fixture)

OWNER = Principal('api-kb-owner', 'test')
MEMBER = Principal('api-kb-member', 'test')
STRANGER = Principal('api-kb-stranger', 'test')


@pytest.fixture
def api(database, deployment_config, tmp_path):
    deployment_config(f'[security]\ncredential_encryption_key = "{Fernet.generate_key().decode()}"\n'
                      f'[knowledge]\ndata_dir = "{tmp_path / "k"}"\nmax_upload_mb = 1\n'
                      # The registry tests point stores at a local address (openspec 2026-11-11 decision 9).
                      '[model_network]\nprivate_host_allowlist = ["127.0.0.1"]\n')
    with database() as db:
        tenant = create_tenant(db, OWNER, 'KB API')
        create_tenant(db, STRANGER, 'Other')
        with db.begin():
            member = resolve_user(db, MEMBER)
            db.add(MembershipRecord(tenant_id=tenant.id, user_id=member.id, role='contributor', status='active',
                                    joined_at=utc_now()))
    identity = [OWNER]

    def session():
        with database() as db:
            yield db
    app.dependency_overrides[get_database_session] = session
    app.dependency_overrides[get_principal] = lambda: identity[0]
    with TestClient(app) as client:
        yield client, f'/api/v1/tenants/{tenant.id}/knowledge', identity, database
    app.dependency_overrides.clear()


def drain(factory):
    while asyncio.run(jobs.run_due(factory, 5)):
        pass


def test_base_document_and_search_flow(api):
    client, path, identity, factory = api
    created = client.post(path.replace('/knowledge', '/admin/knowledge') + '/bases', json={'visibility': 'tenant', 'name': '产品手册', 'indexing_strategy': {'vector': False, 'keyword': True}})
    assert created.status_code == 201, created.text
    kb = created.json()
    assert kb['vector_engine'] == 'sqlite' and kb['vector_store_id'] == 'builtin' and kb['can_edit'] is True
    kb_id = kb['id']
    upload = client.post(f'{path}/bases/{kb_id}/documents',
                         files={'file': ('手册.md', '# 安装\n先运行安装程序。'.encode(), 'text/markdown')})
    assert upload.status_code == 201, upload.text
    doc = upload.json()['document']
    assert doc['parse_status'] == 'pending' and upload.json()['deduplicated'] is False
    again = client.post(f'{path}/bases/{kb_id}/documents', files={'file': ('copy.md', '# 安装\n先运行安装程序。'.encode())})
    assert again.json()['deduplicated'] is True
    drain(factory)
    listed = client.get(f'{path}/bases/{kb_id}/documents').json()
    assert listed['total'] == 1 and listed['items'][0]['parse_status'] == 'completed'
    chunks = client.get(f'{path}/documents/{doc["id"]}/chunks').json()
    assert chunks['total'] == 1 and chunks['items'][0]['section'] == ['安装']
    files = client.get(f'{path}/search', params={'keyword': '手册'}).json()
    assert files['success'] is True and files['total'] == 1
    assert files['data'][0]['knowledge_base_id'] == kb_id
    assert files['data'][0]['knowledge_base_name'] == '产品手册'
    identity[0] = MEMBER
    found = client.post(path + '/search', json={'query': '安装程序'})
    assert found.status_code == 200, found.text
    assert found.json()['items'][0]['filename'] == '手册.md'
    download = client.get(f'{path}/documents/{doc["id"]}/download')
    assert download.status_code == 200 and '安装程序' in download.content.decode()
    # The member did not create the base: changes are refused.
    assert client.delete(f'{path}/documents/{doc["id"]}').status_code == 403
    identity[0] = OWNER
    activity = client.get(f'{path}/bases/{kb_id}/activity').json()['items']
    assert {'knowledge_base.created', 'knowledge_document.uploaded'} <= {item['action'] for item in activity}
    assert client.delete(f'{path}/bases/{kb_id}').status_code == 204
    assert client.get(f'{path}/bases/{kb_id}').status_code == 404


def test_manual_chunks_transfer_copy_and_batch_download(api):
    client, path, _, factory = api
    admin = path.replace('/knowledge', '/admin/knowledge')
    base_body = {'visibility': 'tenant', 'indexing_strategy': {'vector': False, 'keyword': True},
                 'name': '编辑与迁移'}
    source_id = client.post(admin + '/bases', json=base_body).json()['id']
    target_body = {**base_body, 'name': '迁移目标'}
    target_id = client.post(admin + '/bases', json=target_body).json()['id']

    uploaded = client.post(f'{path}/bases/{source_id}/documents',
                           files={'file': ('原文.md', '原文内容。'.encode(), 'text/markdown')})
    assert uploaded.status_code == 201, uploaded.text
    document = uploaded.json()['document']
    drain(factory)
    original_chunk = client.get(f'{path}/documents/{document["id"]}/chunks').json()['items'][0]

    edited = client.put(f'{path}/documents/{document["id"]}/chunks/{original_chunk["id"]}',
                        json={'content': '更新后的内容。', 'expected_revision': 0})
    assert edited.status_code == 200, edited.text
    assert edited.json()['chunk']['content'] == '更新后的内容。'
    assert edited.json()['chunk']['content_revision'] == 1
    revisions = client.get(f'{path}/documents/{document["id"]}/chunks/{original_chunk["id"]}/revisions').json()
    assert [item['content'] for item in revisions['items']] == [original_chunk['content']]
    stale = client.put(f'{path}/documents/{document["id"]}/chunks/{original_chunk["id"]}',
                       json={'content': '并发覆盖。', 'expected_revision': 0})
    assert stale.status_code == 409
    reverted = client.post(f'{path}/documents/{document["id"]}/chunks/{original_chunk["id"]}/revert',
                           json={'revision': 0, 'expected_revision': 1})
    assert reverted.status_code == 200, reverted.text
    assert reverted.json()['chunk']['content'] == original_chunk['content']
    assert reverted.json()['chunk']['content_revision'] == 2

    manual = client.post(f'{path}/bases/{source_id}/manual',
                         json={'title': '手工笔记', 'content': '手工内容。', 'status': 'publish'})
    assert manual.status_code == 201, manual.text
    assert manual.json()['source_type'] == 'manual'
    manual_id = manual.json()['id']
    drain(factory)
    manual_chunks = client.get(f'{path}/documents/{manual_id}/chunks').json()
    assert '手工内容' in manual_chunks['items'][0]['content']
    updated_manual = client.put(f'{path}/manual/{manual_id}',
                                json={'title': '手工笔记', 'content': '更新后的手工内容。', 'status': 'publish'})
    assert updated_manual.status_code == 200, updated_manual.text
    drain(factory)
    assert '更新后的手工内容' in client.get(
        f'{path}/documents/{manual_id}/chunks').json()['items'][0]['content']

    archive = client.post(f'{path}/bases/{source_id}/documents/batch-download',
                          json={'ids': [document['id'], manual_id]})
    assert archive.status_code == 200 and archive.headers['content-type'] == 'application/zip'
    with zipfile.ZipFile(io.BytesIO(archive.content)) as bundle:
        assert {'原文.md', '手工笔记.md'} <= set(bundle.namelist())

    moved = client.post(path + '/move', json={'knowledge_ids': [document['id']], 'source_kb_id': source_id,
                                              'target_kb_id': target_id, 'mode': 'reparse'})
    assert moved.status_code == 200, moved.text
    move_progress = client.get(f'{path}/move/progress/{moved.json()["task_id"]}').json()
    assert move_progress['status'] == 'completed' and move_progress['processed'] == 1
    drain(factory)
    assert document['id'] in {item['id'] for item in
                              client.get(f'{path}/bases/{target_id}/documents').json()['items']}
    assert document['id'] not in {item['id'] for item in
                                  client.get(f'{path}/bases/{source_id}/documents').json()['items']}

    copied = client.post(path + '/copy', json={'source_id': source_id})
    assert copied.status_code == 200, copied.text
    copy_data = copied.json()['data']
    copy_progress = client.get(f'{path}/copy/progress/{copy_data["task_id"]}').json()
    assert copy_progress['success'] is True and copy_progress['data']['status'] == 'completed'
    drain(factory)
    copied_documents = client.get(f'{path}/bases/{copy_data["target_id"]}/documents').json()['items']
    assert len(copied_documents) == 1
    assert copied_documents[0]['filename'] == '手工笔记.md'
    assert copied_documents[0]['source_type'] == 'manual'

    duplicated = client.post(f'{path}/bases/{source_id}/duplicate')
    assert duplicated.status_code == 201, duplicated.text
    assert duplicated.json()['id'] != source_id and '副本' in duplicated.json()['name']


def test_planned_features_and_limits_are_refused(api):
    client, path, identity, _ = api
    planned = client.post(path + '/vector-stores', json={'name': 'w', 'engine': 'pinecone'})
    assert planned.status_code == 422 and planned.json()['error']['code'] == 'capability_planned'
    admin = path.replace('/knowledge', '/admin/knowledge')
    denied = client.post(admin + '/bases', json={'visibility': 'tenant', 'name': '无索引',
                                                  'indexing_strategy': {'vector': False, 'keyword': False}})
    assert denied.status_code == 422 and denied.json()['error']['code'] == 'invalid_request'
    kb_id = client.post(admin + '/bases', json={'visibility': 'tenant', 'name': 'x',
                                                 'indexing_strategy': {'vector': False, 'keyword': True}}).json()['id']
    too_big = client.post(f'{path}/bases/{kb_id}/documents', files={'file': ('a.txt', b'x' * (1024 * 1024 + 1))})
    assert too_big.status_code == 422
    unsupported = client.post(f'{path}/bases/{kb_id}/documents', files={'file': ('a.exe', b'x')})
    assert unsupported.status_code == 422
    store = client.post(path + '/vector-stores', json={'name': 'w', 'engine': 'weaviate'})
    assert store.json()['error']['code'] == 'capability_planned'
    identity[0] = STRANGER
    assert client.get(path + '/bases').status_code == 404


def test_vector_store_registry_hides_secrets(api, monkeypatch):
    client, path, identity, factory = api
    listed = client.get(path + '/vector-stores').json()['items']
    assert listed[0]['id'] == 'builtin' and listed[0]['engine'] == 'sqlite'

    async def reachable(self):
        return {'engine': 'qdrant'}

    with monkeypatch.context() as patch:
        patch.setattr(QdrantVectorIndex, 'ping', reachable)
        created = client.post(path + '/vector-stores', json={
            'name': 'Qdrant 测试', 'engine': 'qdrant',
            'connection_config': {'url': 'http://127.0.0.1:1', 'api_key': 'secret-key'}})
    assert created.status_code == 201, created.text
    assert created.json()['connection_config']['api_key'] == '******'
    store_id = created.json()['id']
    with factory() as db:
        stored = db.get(VectorStoreRecord, __import__('uuid').UUID(store_id)).connection_config['api_key']
        assert stored.startswith('enc:') and 'secret-key' not in stored
    updated = client.put(f'{path}/vector-stores/{store_id}', json={
        'name': 'Qdrant', 'connection_config': {'url': 'http://127.0.0.1:9', 'api_key': 'replaced'},
        'index_config': {'collection_prefix': 'changed_'}})
    assert updated.status_code == 200
    assert updated.json()['name'] == 'Qdrant'
    assert updated.json()['connection_config']['url'] == 'http://127.0.0.1:1'
    assert updated.json()['connection_config']['api_key'] == '******'
    assert updated.json()['index_config'] == {}
    with factory() as db:
        row = db.get(VectorStoreRecord, __import__('uuid').UUID(store_id))
        assert row.connection_config['api_key'] == stored
        assert row.connection_config['url'] == 'http://127.0.0.1:1'
        assert row.index_config == {}
    test = client.post(f'{path}/vector-stores/{store_id}/test').json()
    assert test['ok'] is False and test['code'] == 'connection_failed'
    assert client.post(f'{path}/vector-stores/builtin/test').json()['ok'] is True
    identity[0] = MEMBER
    assert client.post(path + '/vector-stores', json={'name': 'm', 'engine': 'sqlite',
                                                      'connection_config': {'path': 'x.db'}}).status_code == 403
    identity[0] = OWNER
    kb = client.post(path.replace('/knowledge', '/admin/knowledge') + '/bases', json={'visibility': 'tenant', 'name': 'q', 'vector_store_id': store_id,
                                            'indexing_strategy': {'vector': False, 'keyword': True}})
    assert kb.status_code == 422  # Qdrant needs vectors
    assert client.delete(f'{path}/vector-stores/{store_id}').status_code == 204


def test_vector_store_create_requires_reachable_connection(api):
    client, path, _, factory = api
    failed = client.post(path + '/vector-stores', json={
        'name': '不可达', 'engine': 'qdrant',
        'connection_config': {'url': 'http://127.0.0.1:1'}})
    assert failed.status_code == 422, failed.text
    assert failed.json()['error']['code'] == 'invalid_configuration'
    with factory() as db:
        assert db.scalars(select(VectorStoreRecord)).all() == []

    missing = client.post(path + '/vector-stores', json={
        'name': '缺地址', 'engine': 'qdrant', 'connection_config': {}})
    assert missing.status_code == 422, missing.text
    assert missing.json()['error']['code'] == 'invalid_configuration'


def test_vector_store_draft_test_does_not_require_name(api, monkeypatch):
    client, path, _, _ = api

    async def reachable(self):
        return {'engine': 'qdrant'}

    monkeypatch.setattr(QdrantVectorIndex, 'ping', reachable)
    result = client.post(path + '/vector-stores/test', json={
        'engine': 'qdrant', 'connection_config': {'url': 'http://127.0.0.1:6333'}})
    assert result.status_code == 200, result.text
    assert result.json()['ok'] is True


def test_vector_store_create_rejects_duplicate_name_endpoint_and_index(api, monkeypatch):
    client, path, _, _ = api

    async def reachable(self):
        return {'engine': 'qdrant'}

    monkeypatch.setattr(QdrantVectorIndex, 'ping', reachable)

    def create(name: str, port: int, prefix: str):
        return client.post(path + '/vector-stores', json={
            'name': name, 'engine': 'qdrant',
            'connection_config': {'url': f'http://127.0.0.1:{port}'},
            'index_config': {'collection_prefix': prefix}})

    assert create('生产', 6333, 'nexus_prod_').status_code == 201
    duplicate_name = create('生产', 6334, 'nexus_other_')
    assert duplicate_name.status_code == 409, duplicate_name.text
    duplicate_config = create('副本', 6333, 'nexus_prod_')
    assert duplicate_config.status_code == 409, duplicate_config.text
    assert create('不同索引', 6333, 'nexus_other_').status_code == 201
    assert create('不同端点', 6335, 'nexus_prod_').status_code == 201


def test_capabilities_reflect_implemented_features(api):
    client, path, _, _ = api
    items = {(i['group'], i['key']): i for i in client.get(path + '/capabilities').json()['items']}
    assert items[('kb_type', 'document')]['status'] == 'available'
    assert items[('vector_engine', 'milvus')]['verified'] is False
    assert items[('kb_type', 'wiki')]['status'] == 'available' and items[('kb_type', 'wiki')]['verified'] is False
    assert items[('kb_feature', 'retrieval_test')]['status'] == 'available'


def test_vector_store_types_list_every_engine(api):
    client, path, _, _ = api
    items = {item['type']: item for item in client.get(path + '/vector-store-types').json()['items']}
    assert {'sqlite', 'postgres', 'qdrant', 'elasticsearch', 'milvus', 'weaviate'} <= set(items)
    assert items['milvus']['status'] == 'available' and items['milvus']['verified'] is False
    milvus_fields = {field['name']: field for field in items['milvus']['connection_fields']}
    assert {'username', 'password'} <= set(milvus_fields) and 'token' not in milvus_fields
    assert milvus_fields['password']['sensitive'] is True
    postgres_fields = {field['name']: field for field in items['postgres']['connection_fields']}
    assert {'host', 'port', 'database', 'username', 'password'} <= set(postgres_fields) and 'dsn' not in postgres_fields
    assert postgres_fields['password']['sensitive'] is True
    assert items['weaviate']['status'] == 'planned' and items['weaviate']['connection_fields'] == []


def test_chunk_preview_parser_engines_and_engine_rules(api):
    client, path, _, _ = api
    preview = client.post(path + '/chunk-preview', json={
        'text': '# 甲\n' + '正文。' * 80 + '\n# 乙\n' + '正文。' * 80,
        'chunking_config': {'chunk_size': 200, 'chunk_overlap': 20, 'strategy': 'auto'}})
    assert preview.status_code == 200, preview.text
    data = preview.json()['data']
    assert data['selected_tier'] == 'heading' and data['stats']['count'] >= 4
    bad = client.post(path + '/chunk-preview', json={'text': 'x', 'chunking_config': {'chunk_size': 50}})
    assert bad.status_code == 422
    engines = {e['Name']: e for e in client.get(path + '/parser-engines').json()['data']}
    assert engines['builtin']['Available'] and 'docx' in engines['builtin']['FileTypes']
    assert not engines['mineru']['Available'] and engines['mineru']['UnavailableReason'].startswith('未配置')  # implemented, not set up
    assert engines['anydoc']['Available'] and 'doc' in engines['anydoc']['FileTypes']  # in-process, nothing to set up
    assert not engines['markitdown']['Available'] and engines['markitdown']['UnavailableReason'].startswith('待实现')
    rule = client.post(path.replace('/knowledge', '/admin/knowledge') + '/bases', json={'visibility': 'tenant', 'name': 'r', 'indexing_strategy': {'vector': False, 'keyword': True},
                                              'settings': {'chunking_config': {'parser_engine_rules': [
                                                  {'file_types': ['pdf'], 'engine': 'markitdown'}]}}})
    assert rule.status_code == 422 and rule.json()['error']['code'] == 'capability_planned'


def test_workspace_cannot_create_but_assigned_maintainer_can_upload(api):
    """普通建库入口对所有员工角色关闭；企业创建和点名维护仍走服务端授权。"""
    client, path, identity, factory = api
    payload = {'name': '仅企业可建库', 'indexing_strategy': {'vector': False, 'keyword': True}}
    assert client.post(path + '/bases', json=payload).status_code == 403
    identity[0] = MEMBER
    assert client.post(path + '/bases', json=payload).status_code == 403
    admin = path.replace('/knowledge', '/admin/knowledge')
    assert client.post(admin + '/bases', json=payload).status_code == 403
    identity[0] = OWNER
    created = client.post(admin + '/bases', json=payload)
    assert created.status_code == 201, created.text
    kb_id = created.json()['id']
    with factory() as db:
        member_id = str(resolve_user(db, MEMBER).id)
    granted = client.post(f'{admin}/bases/{kb_id}/maintainers', json={'user_id': member_id})
    assert granted.status_code == 201, granted.text
    identity[0] = MEMBER
    assert client.get(f'{path}/bases/{kb_id}').status_code == 200
    uploaded = client.post(f'{path}/bases/{kb_id}/documents', files={'file': ('维护.md', '允许维护已有库'.encode())})
    assert uploaded.status_code == 201, uploaded.text
    assert client.post(path + '/bases', json={**payload, 'name': '仍然不可建库'}).status_code == 403


def test_document_folders_and_targeted_upload_are_shared_by_both_routes(api):
    client, path, identity, _ = api
    admin = path.replace('/knowledge', '/admin/knowledge')
    created = client.post(admin + '/bases', json={'visibility': 'tenant', 'name': '目录上传',
                          'indexing_strategy': {'vector': False, 'keyword': True}})
    assert created.status_code == 201, created.text
    kb_id = created.json()['id']
    workspace_base = f'{path}/bases/{kb_id}'
    admin_base = f'{admin}/bases/{kb_id}'
    folders = workspace_base + '/folders'

    assert client.post(folders, json={'path': '资料/空目录'}).json() == {'path': '资料/空目录'}
    assert client.post(admin_base + '/folders', json={'path': '资料/空目录'}).status_code == 201
    empty = client.get(folders).json()['folders'][0]['children'][0]
    assert empty == {'path': '资料/空目录', 'name': '空目录', 'document_count': 0, 'total_count': 0, 'children': []}

    def upload(base, data, **fields):
        result = client.post(base + '/documents', data=fields, files={'file': ('same.txt', data)})
        assert result.status_code == 201, result.text
        return result.json()

    first = upload(workspace_base, b'indexed text', folder_path='资料/空目录')
    second = upload(admin_base, b'indexed text', filename='资料/导入目录/子目录/same.txt')
    assert first['document']['folder_path'] == '资料/空目录'
    assert second['document']['folder_path'] == '资料/导入目录/子目录'
    assert first['document']['id'] != second['document']['id']
    assert upload(admin_base, b'indexed text', folder_path='资料/空目录')['deduplicated']
    updated = upload(workspace_base, b'new version', folder_path='资料/空目录')['document']
    assert updated['id'] == first['document']['id'] and updated['latest_version']['version'] == 2
    rows = client.get(admin_base + '/documents', params={'folder_path': '资料/空目录', 'folder_recursive': False}).json()
    assert [doc['id'] for doc in rows['items']] == [updated['id']]
    assert client.get(folders).json()['folders'][0]['total_count'] == 2
    assert client.put(folders, json={'source': '资料/导入目录', 'target': '资料/空目录'}).status_code == 200
    assert client.put(folders, json={'source': '资料/空目录/子目录', 'target': '资料/空目录'}).status_code == 409
    assert client.post(folders, json={'path': '资料/../错误'}).status_code == 422

    identity[0] = MEMBER
    assert client.get(folders).status_code == 200
    assert client.post(folders, json={'path': '未经授权'}).status_code == 403
    assert client.post(admin_base + '/documents', data={'folder_path': '资料'},
                       files={'file': ('x.txt', b'x')}).status_code == 403

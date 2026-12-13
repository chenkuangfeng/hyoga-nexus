"""Graph builds, search and tools on SQLite with a scripted chat model (openspec 2026-11-06-knowledge-base K2)."""
import asyncio
import json
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from nexus_core.platform import utc_now
from nexus_platform.knowledge import chunks as chunk_service, jobs, service
from nexus_platform.knowledge.graph import build, llm, microsoft, search as graph_search, views
from nexus_platform.persistence.models import (BackgroundJobRecord, GraphBuildRecord, GraphEntityRecord,
                                               GraphExtractionCacheRecord, KnowledgeBaseRecord, KnowledgeChunkRecord,
                                               KnowledgeDocumentRecord)

from test_knowledge_service import OWNER, drain, env, find, upload  # noqa: F401 (pytest fixture)
import test_knowledge_tools as kt
from test_knowledge_tools import _agent, _run
from test_platform import database  # noqa: F401 (pytest fixture)

TEXTS = {
    '公司.md': '# 公司\n甲公司由张三创立，总部位于上海。甲公司生产乙产品。',
    '产品.md': '# 产品\n乙产品面向企业客户销售，由丙团队维护。丙团队隶属于甲公司。',
}


class ScriptedModel:
    """Answers extraction by keyword, and community reports; counts calls."""

    def __init__(self):
        self.calls = []

    async def __call__(self, factory, tenant, user, model, purpose, system, text, max_tokens, reasoning_effort='auto'):
        self.calls.append(('report' if '社区' in system else 'extract', text))
        if '社区' in system:
            return json.dumps({'title': '甲公司及产品', 'summary': '甲公司生产乙产品，由丙团队维护。'}, ensure_ascii=False)
        entities, relations = [], []
        if '甲公司' in text:
            entities += [{'name': '甲公司', 'type': '组织', 'description': '一家公司'},
                         {'name': '张三', 'type': '人物', 'description': '创始人'}]
            relations.append({'source': '张三', 'target': '甲公司', 'description': '创立', 'weight': 6})
        if '乙产品' in text:
            entities.append({'name': '乙产品', 'type': '产品', 'description': '面向企业的产品'})
            relations.append({'source': '甲公司', 'target': '乙产品', 'description': '生产', 'weight': 5})
        if '丙团队' in text:
            entities.append({'name': '丙团队', 'type': '组织', 'description': '维护团队'})
            relations.append({'source': '丙团队', 'target': '乙产品', 'description': '维护', 'weight': 4})
        return json.dumps({'entities': entities, 'relations': relations}, ensure_ascii=False)


@pytest.fixture
def graph_env(env, monkeypatch):
    factory, tenant_id, _, owner, member, _ = env
    monkeypatch.setattr(service, '_authorize_chat_model', lambda *args: None)
    model = ScriptedModel()
    llm.set_completer(model)
    yield factory, tenant_id, owner, member, model
    llm.set_completer(None)


def make_graph_kb(factory, tenant_id, owner, mode='graphrag_light'):
    settings = {'graph': {'mode': mode, 'model_id': str(uuid4()), 'entity_types': ['组织', '人物', '产品']}}
    with factory() as db, db.begin():
        return service.create_base(db, tenant_id, owner, visibility='tenant', name=f'图谱-{mode}', settings=settings,
                                   indexing={'vector': False, 'keyword': True, 'graph': True}).id


def run_builds(factory, delay_past=True):
    if delay_past:
        with factory() as db, db.begin():
            for b in db.scalars(select(GraphBuildRecord).where(GraphBuildRecord.state == 'pending')):
                b.available_at = utc_now()
    return asyncio.run(build.run_due(factory, 5))


def test_build_extracts_merges_and_caches(graph_env):
    factory, tenant_id, owner, member, model = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    for name, text in TEXTS.items():
        upload(factory, tenant_id, owner, kb_id, name, text.encode())
    drain(factory)
    with factory() as db:
        assert db.scalars(select(GraphBuildRecord).where(GraphBuildRecord.state == 'pending')).all()  # debounced build
    assert run_builds(factory) >= 1
    with factory() as db:
        ready = db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.state == 'ready'))
        assert (ready.entity_count, ready.relation_count) == (4, 3)  # 甲公司 merged across both documents
        assert ready.progress['model_calls'] == 2
        assert ready.progress['events'][-1]['stage'] == 'done'
        assert any(event.get('stage') == 'extract' and event.get('total') == 2 for event in ready.progress['events'])
        names = sorted(e.name for e in db.scalars(select(GraphEntityRecord)))
        assert names == ['丙团队', '乙产品', '张三', '甲公司']
    calls_before = len(model.calls)
    # A rebuild without document changes reuses the cache: no model call.
    with factory() as db, db.begin():
        service.rebuild_base(db, tenant_id, owner, kb_id)
    run_builds(factory)  # documents are being re-indexed: the build waits
    with factory() as db:
        assert db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.state == 'ready')) is not None
        assert db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.state == 'pending')) is not None
    drain(factory)
    run_builds(factory)
    assert len(model.calls) == calls_before
    with factory() as db:
        assert db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.state == 'superseded')) is not None
        assert len(db.scalars(select(GraphEntityRecord)).all()) == 4  # the old build's rows were deleted


def test_expired_running_build_is_reclaimed_with_recovery_marker(graph_env):
    factory, tenant_id, owner, _, _ = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    upload(factory, tenant_id, owner, kb_id, '公司.md', TEXTS['公司.md'].encode())
    drain(factory)
    with factory() as db, db.begin():
        record = db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb_id))
        record.state, record.attempts, record.available_at = 'running', 1, utc_now() - timedelta(seconds=1)
        build_id = record.id

    assert build.claim(factory) == [build_id]

    with factory() as db:
        record = db.get(GraphBuildRecord, build_id)
        assert (record.state, record.stage, record.attempts) == ('running', 'recovering', 2)
        assert record.progress['recovered'] is True and record.error == build.INTERRUPTED
        assert record.available_at > utc_now().replace(tzinfo=None)


def test_running_build_heartbeat_extends_its_lease(graph_env, monkeypatch):
    factory, tenant_id, owner, _, _ = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    upload(factory, tenant_id, owner, kb_id, '公司.md', TEXTS['公司.md'].encode())
    drain(factory)
    with factory() as db, db.begin():
        record = db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb_id))
        record.state, record.available_at = 'running', utc_now() - timedelta(minutes=1)
        build_id = record.id
    before = (utc_now() - timedelta(minutes=1)).replace(tzinfo=None)
    monkeypatch.setattr(build, 'HEARTBEAT_SECONDS', 0.01)

    async def scenario():
        task = asyncio.create_task(build._heartbeat(factory, build_id))
        await asyncio.sleep(0.05)
        with factory() as db, db.begin():
            db.get(GraphBuildRecord, build_id).state = 'ready'
        await asyncio.wait_for(task, timeout=1)

    asyncio.run(scenario())
    with factory() as db:
        record = db.get(GraphBuildRecord, build_id)
        assert record.available_at > before
        assert record.available_at > utc_now().replace(tzinfo=None) + build.LEASE / 2


def test_repeated_interruptions_fail_and_remove_the_snapshot(graph_env):
    factory, tenant_id, owner, _, _ = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    upload(factory, tenant_id, owner, kb_id, '公司.md', TEXTS['公司.md'].encode())
    drain(factory)
    with factory() as db, db.begin():
        record = db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb_id))
        record.state, record.attempts, record.available_at = 'running', build.MAX_ATTEMPTS, utc_now()
        record.mode = microsoft.MODE
        build_id = record.id
    snapshot = microsoft.directory(tenant_id, kb_id, build_id)
    (snapshot / 'cache').mkdir(parents=True)
    (snapshot / 'cache' / 'partial.json').write_text('{}')

    assert asyncio.run(build.run_due(factory, 1)) == 1

    with factory() as db:
        record = db.get(GraphBuildRecord, build_id)
        assert (record.state, record.stage) == ('failed', 'failed')
        assert record.error == build.INTERRUPTED_TOO_OFTEN
    assert not snapshot.exists()


def test_orphan_cleanup_keeps_active_snapshots_and_removes_terminal_ones(graph_env):
    factory, tenant_id, owner, _, _ = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    upload(factory, tenant_id, owner, kb_id, '公司.md', TEXTS['公司.md'].encode())
    drain(factory)
    with factory() as db:
        active = db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb_id))
        active_id = active.id
    active_path = microsoft.directory(tenant_id, kb_id, active_id)
    orphan_path = microsoft.directory(tenant_id, kb_id, uuid4())
    active_path.mkdir(parents=True)
    orphan_path.mkdir(parents=True)

    assert asyncio.run(build.cleanup_orphans(factory)) == 1

    assert active_path.is_dir()
    assert not orphan_path.exists()


def test_graph_build_waits_until_the_upload_batch_is_indexed(graph_env):
    factory, tenant_id, owner, _, _ = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    for name, text in TEXTS.items():
        upload(factory, tenant_id, owner, kb_id, name, text.encode())

    assert asyncio.run(jobs.run_due(factory, 1)) == 1
    with factory() as db:
        assert db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb_id)) is None

    assert asyncio.run(jobs.run_due(factory, 1)) == 1
    with factory() as db:
        builds = db.scalars(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb_id)).all()
        assert len(builds) == 1 and builds[0].state == 'pending'
        assert builds[0].available_at <= utc_now().replace(tzinfo=None)
        job_rows = db.scalars(select(BackgroundJobRecord).where(
            BackgroundJobRecord.kind == 'knowledge.graph.build',
            BackgroundJobRecord.resource_id == str(builds[0].id))).all()
        assert len(job_rows) == 1 and job_rows[0].state == 'pending'


def test_pending_build_delay_refreshes_its_unified_job(graph_env):
    factory, tenant_id, owner, _, _ = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    upload(factory, tenant_id, owner, kb_id, '公司.md', TEXTS['公司.md'].encode())
    drain(factory)
    with factory() as db:
        pending = db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb_id))
        build_id = pending.id
        job = db.scalar(select(BackgroundJobRecord).where(
            BackgroundJobRecord.kind == 'knowledge.graph.build', BackgroundJobRecord.resource_id == str(build_id)))
        job_id, before = job.id, job.run_at
    with factory() as db, db.begin():
        kb = db.get(KnowledgeBaseRecord, kb_id)
        build.schedule(db, kb, owner, delay=timedelta(minutes=12))
    with factory() as db:
        job = db.get(BackgroundJobRecord, job_id)
        assert job.run_at > before
        assert job.state == 'pending'


def test_document_delete_cancels_running_build_and_schedules_immediately(graph_env):
    factory, tenant_id, owner, _, _ = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    doc_id, _ = upload(factory, tenant_id, owner, kb_id, '公司.md', TEXTS['公司.md'].encode())
    drain(factory)
    with factory() as db, db.begin():
        old = db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb_id))
        old_id = old.id
        old.state, old.stage, old.attempts = 'running', 'extract', 1
        job = db.scalar(select(BackgroundJobRecord).where(
            BackgroundJobRecord.kind == 'knowledge.graph.build',
            BackgroundJobRecord.resource_id == str(old_id)))
        job.state, job.lease_owner, job.lease_until = 'running', 'test-worker', utc_now() + timedelta(minutes=5)

    with factory() as db, db.begin():
        service.delete_document(db, tenant_id, owner, doc_id)

    with factory() as db:
        assert db.get(GraphBuildRecord, old_id).state == 'cancelled'
        assert db.get(BackgroundJobRecord, job.id).cancellation_requested_at is not None
        pending = db.scalar(select(GraphBuildRecord).where(
            GraphBuildRecord.kb_id == kb_id, GraphBuildRecord.state == 'pending'))
        assert pending is not None and pending.available_at <= utc_now().replace(tzinfo=None)
        next_job = db.scalar(select(BackgroundJobRecord).where(
            BackgroundJobRecord.kind == 'knowledge.graph.build',
            BackgroundJobRecord.resource_id == str(pending.id)))
        assert next_job.state == 'pending' and next_job.run_at <= utc_now().replace(tzinfo=None)


def test_upload_cancels_running_build_then_schedules_after_index(graph_env):
    factory, tenant_id, owner, _, _ = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    upload(factory, tenant_id, owner, kb_id, '公司.md', TEXTS['公司.md'].encode())
    drain(factory)
    run_builds(factory)
    with factory() as db, db.begin():
        views.request_rebuild(db, db.get(KnowledgeBaseRecord, kb_id), owner)
        old = db.scalar(select(GraphBuildRecord).where(
            GraphBuildRecord.kb_id == kb_id, GraphBuildRecord.state == 'pending'))
        old.state, old.stage, old.attempts = 'running', 'extract', 1
        old_id = old.id
        job = db.scalar(select(BackgroundJobRecord).where(
            BackgroundJobRecord.kind == 'knowledge.graph.build',
            BackgroundJobRecord.resource_id == str(old_id)))
        job.state, job.lease_owner, job.lease_until = 'running', 'test-worker', utc_now() + timedelta(minutes=5)

    upload(factory, tenant_id, owner, kb_id, '产品.md', TEXTS['产品.md'].encode())
    with factory() as db:
        assert db.get(GraphBuildRecord, old_id).state == 'cancelled'
        assert db.scalar(select(GraphBuildRecord).where(
            GraphBuildRecord.kb_id == kb_id, GraphBuildRecord.state == 'pending')) is None

    drain(factory)
    with factory() as db:
        pending = db.scalar(select(GraphBuildRecord).where(
            GraphBuildRecord.kb_id == kb_id, GraphBuildRecord.state == 'pending'))
        assert pending is not None and pending.available_at <= utc_now().replace(tzinfo=None)


def test_chunk_edit_cancels_running_build_and_schedules_immediately(graph_env):
    factory, tenant_id, owner, _, _ = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    upload(factory, tenant_id, owner, kb_id, '公司.md', TEXTS['公司.md'].encode())
    drain(factory)
    run_builds(factory)
    with factory() as db:
        chunk = db.scalar(select(KnowledgeChunkRecord).where(KnowledgeChunkRecord.kb_id == kb_id))
        chunk_id = chunk.id
    with factory() as db, db.begin():
        views.request_rebuild(db, db.get(KnowledgeBaseRecord, kb_id), owner)
        old = db.scalar(select(GraphBuildRecord).where(
            GraphBuildRecord.kb_id == kb_id, GraphBuildRecord.state == 'pending'))
        old_id = old.id
        old.state, old.stage, old.attempts = 'running', 'extract', 1

    with factory() as db, db.begin():
        chunk_service.update_chunk(db, tenant_id, owner, chunk_id, content='甲公司已迁至杭州。')

    with factory() as db:
        assert db.get(GraphBuildRecord, old_id).state == 'cancelled'
        pending = db.scalar(select(GraphBuildRecord).where(
            GraphBuildRecord.kb_id == kb_id, GraphBuildRecord.state == 'pending'))
        assert pending is not None and pending.available_at <= utc_now().replace(tzinfo=None)


def test_run_build_watcher_aborts_work_after_cancel(graph_env, monkeypatch):
    factory, tenant_id, owner, _, _ = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    upload(factory, tenant_id, owner, kb_id, '公司.md', TEXTS['公司.md'].encode())
    drain(factory)
    with factory() as db, db.begin():
        record = db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb_id))
        build_id = record.id
        record.state, record.attempts = 'running', 1

    async def never_finishes(factory, build_id):
        await asyncio.sleep(60)

    monkeypatch.setattr(build, '_build', never_finishes)
    monkeypatch.setattr(build, 'CANCEL_POLL_SECONDS', 0.01)

    async def scenario():
        task = asyncio.create_task(build.run_build(factory, build_id))
        await asyncio.sleep(0.05)
        with factory() as db, db.begin():
            db.get(GraphBuildRecord, build_id).state = 'cancelled'
        return await asyncio.wait_for(task, timeout=2)

    assert asyncio.run(scenario()) == 'cancelled'
    with factory() as db:
        assert db.get(GraphBuildRecord, build_id).state == 'cancelled'


def test_background_graph_claim_counts_attempts_and_marks_recovery(graph_env):
    from nexus_worker.background import _claim_graph_build

    factory, tenant_id, owner, _, _ = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    upload(factory, tenant_id, owner, kb_id, '公司.md', TEXTS['公司.md'].encode())
    drain(factory)
    with factory() as db:
        build_id = db.scalar(select(GraphBuildRecord.id).where(GraphBuildRecord.kb_id == kb_id))

    _claim_graph_build(factory, build_id)
    with factory() as db:
        row = db.get(GraphBuildRecord, build_id)
        assert (row.state, row.attempts) == ('running', 1)
        assert row.progress['events'][-1]['message'] == '构建开始执行'

    _claim_graph_build(factory, build_id)
    with factory() as db:
        row = db.get(GraphBuildRecord, build_id)
        assert (row.state, row.stage, row.attempts) == ('running', 'recovering', 2)
        assert row.error == build.INTERRUPTED and row.progress['recovered'] is True


def test_manual_rebuild_advances_the_pending_build_without_scheduling_another(graph_env):
    from nexus_platform.knowledge.graph import views
    factory, tenant_id, owner, _, _ = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    for name, text in TEXTS.items():
        upload(factory, tenant_id, owner, kb_id, name, text.encode())
    drain(factory)

    with factory() as db:
        pending = db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb_id))
        pending_id = pending.id
        assert pending.state == 'pending'
    with factory() as db, db.begin():
        result = views.request_rebuild(db, db.get(KnowledgeBaseRecord, kb_id), owner)
        assert result['id'] == str(pending_id)
    with factory() as db:
        builds = db.scalars(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb_id)).all()
        assert len(builds) == 1
        assert builds[0].available_at <= utc_now().replace(tzinfo=None)
        job = db.scalar(select(BackgroundJobRecord).where(
            BackgroundJobRecord.kind == 'knowledge.graph.build', BackgroundJobRecord.resource_id == str(pending_id)))
        assert job is not None and job.state == 'pending'
        assert job.run_at <= utc_now().replace(tzinfo=None)

    assert asyncio.run(build.run_due(factory, 5)) == 1
    with factory() as db:
        builds = db.scalars(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb_id)).all()
        assert len(builds) == 1 and builds[0].state == 'ready'


def test_graph_progress_events_are_bounded(graph_env):
    factory, tenant_id, owner, _, _ = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    upload(factory, tenant_id, owner, kb_id, '公司.md', TEXTS['公司.md'].encode())
    drain(factory)
    with factory() as db:
        build_id = db.scalar(select(GraphBuildRecord.id).where(GraphBuildRecord.kb_id == kb_id))

    for index in range(20):
        build._progress(factory, build_id, 'extract', done=index + 1, total=20)

    with factory() as db:
        events = db.get(GraphBuildRecord, build_id).progress['events']
        assert len(events) == build.EVENT_LIMIT
        assert events[0]['done'] == 9 and events[-1]['done'] == 20
        assert events[-1]['message'] == '已处理 20/20 个分段'


def test_graph_status_reports_documents_not_covered_by_the_visible_snapshot(graph_env):
    from nexus_platform.knowledge.graph import views
    factory, tenant_id, owner, _, _ = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    upload(factory, tenant_id, owner, kb_id, '公司.md', TEXTS['公司.md'].encode())
    drain(factory)
    run_builds(factory)
    upload(factory, tenant_id, owner, kb_id, '产品.md', TEXTS['产品.md'].encode())

    with factory() as db:
        pending = views.status(db, db.get(KnowledgeBaseRecord, kb_id))
        assert pending['ready'] is not None and pending['latest'] is None
        assert pending['unindexed_documents'] == 1  # visible while the new file is still parsing

    drain(factory)

    with factory() as db:
        result = views.status(db, db.get(KnowledgeBaseRecord, kb_id))
        assert result['ready'] is not None and result['latest']['state'] == 'pending'
        assert result['unindexed_documents'] == 1


def test_general_mode_builds_community_reports(graph_env, monkeypatch):
    from nexus_knowledge.graph import community as community_rules
    monkeypatch.setattr(community_rules, 'MIN_SIZE', 2)  # the fixture graph has only four entities
    factory, tenant_id, owner, member, model = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner, 'graphrag_general')
    for name, text in TEXTS.items():
        upload(factory, tenant_id, owner, kb_id, name, text.encode())
    drain(factory)
    run_builds(factory)
    with factory() as db:
        ready = db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.state == 'ready'))
        assert ready.community_count >= 1
        result = asyncio.run(views.browse(db, tenant_id, owner, kb_id, resource='communities', query='', offset=0,
                                          limit=10))
        assert result['total'] >= 1 and result['items'][0]['title'] == '甲公司及产品'
        assert result['items'][0]['size'] >= 2
    assert any(kind == 'report' for kind, _ in model.calls)


def test_agent_tools_return_graph_context_with_citable_handles(graph_env, monkeypatch):
    monkeypatch.setattr(kt, 'OWNER', OWNER)
    factory, tenant_id, owner, member, model = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    for name, text in TEXTS.items():
        upload(factory, tenant_id, owner, kb_id, name, text.encode())
    drain(factory)
    run_builds(factory)
    from nexus_platform.tenants.service import create_tenant  # noqa: F401
    from nexus_platform.persistence.models import TenantRecord
    with factory() as db:
        tenant = db.get(TenantRecord, tenant_id)
    version = _agent(factory, tenant, [kb_id], tools=['search_knowledge', 'read_document', 'list_documents',
                                                       'query_knowledge_graph'])
    _, context, store = _run(factory, tenant, version)
    found = asyncio.run(store.search_knowledge('甲公司生产什么', [], 5, context.progress.state))
    assert '<knowledge_graph>' in found and '甲公司' in found and '乙产品' in found and '[ID:' in found
    answer = asyncio.run(store.query_knowledge_graph(['丙团队'], None, 2, context.progress.state))
    assert '丙团队' in answer and '维护' in answer and '[ID:' in answer
    assert 'No matching entities' in asyncio.run(store.query_knowledge_graph(['不存在的名字'], None, 2, context.progress.state))


def test_replaced_document_content_is_not_returned_before_the_rebuild(graph_env):
    factory, tenant_id, owner, member, model = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    doc_id, _ = upload(factory, tenant_id, owner, kb_id, '公司.md', TEXTS['公司.md'].encode())
    drain(factory)
    run_builds(factory)

    def lookup(names):
        async def go():
            with factory() as db:
                from nexus_platform.knowledge import search as base_search
                scoped, _ = base_search.resolve_scope(db, tenant_id, member)
                item = scoped[0]
                build_row = graph_search.ready_build(db, item.kb.id)
                from nexus_knowledge.graph.retrieve import Limits
                return await graph_search.lookup_entities(factory, db, item.kb, build_row, set(item.version_ids), names, Limits())
        return asyncio.run(go())

    assert {e.name for e in lookup(['甲公司']).entities} >= {'甲公司', '张三'}
    # The document is replaced; the old graph elements must disappear at once, before any rebuild ran.
    upload(factory, tenant_id, owner, kb_id, '公司.md', '全新的内容，只有丁机构。'.encode())
    drain(factory)
    assert lookup(['甲公司']).empty()
    # Deleting the document also hides everything.
    with factory() as db, db.begin():
        service.delete_document(db, tenant_id, owner, doc_id)
    assert lookup(['甲公司']).empty()


def test_failed_model_marks_the_build_failed_without_touching_the_visible_graph(graph_env):
    factory, tenant_id, owner, member, model = graph_env
    kb_id = make_graph_kb(factory, tenant_id, owner)
    upload(factory, tenant_id, owner, kb_id, '公司.md', TEXTS['公司.md'].encode())
    drain(factory)
    run_builds(factory)

    async def broken(*args):
        raise RuntimeError('provider down')
    llm.set_completer(broken)
    upload(factory, tenant_id, owner, kb_id, '产品.md', TEXTS['产品.md'].encode())
    drain(factory)
    for _ in range(build.MAX_ATTEMPTS + 1):
        with factory() as db, db.begin():
            for b in db.scalars(select(GraphBuildRecord).where(GraphBuildRecord.state == 'pending')):
                b.available_at = utc_now()
        asyncio.run(build.run_due(factory, 5))
    with factory() as db:
        failed = db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.state == 'failed'))
        assert failed is not None and 'RuntimeError' in failed.error
        assert db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.state == 'ready')) is not None


def test_knowledge_completer_retries_model_rate_limit(monkeypatch):
    from types import SimpleNamespace

    from nexus_core.runtime import ModelChunk
    from nexus_runtimes.native.models.errors import ModelFault
    from nexus_worker import knowledge_index
    from nexus_worker.model_routing import reset_process_cooldowns
    from runtime_test_policy import policy

    reset_process_cooldowns()

    calls = []

    class LimitedModel:
        async def stream(self, request):
            calls.append(request)
            if len(calls) == 1:
                raise ModelFault('model_rate_limited')
            yield ModelChunk('text', text='ok')
            yield ModelChunk('done', finish_reason='stop')

        async def close(self):
            pass

    class Lease:
        def reveal_for_call(self):
            return 'test-key'

    call = SimpleNamespace(model_name='test-model', options={'protocol': 'openai_chat_completions'}, lease=Lease())
    monkeypatch.setattr('nexus_platform.models.provider_settings.owner_model_call', lambda *args, **kwargs: call)
    monkeypatch.setattr('nexus_runtimes.native.models.factory.create_model', lambda **kwargs: LimitedModel())
    monkeypatch.setattr(knowledge_index, '_background_policy',
                        lambda: policy(model_retries=2, retry_delay_seconds=0))

    result = asyncio.run(knowledge_index.knowledge_completer(
        None, uuid4(), uuid4(), uuid4(), 'knowledge.graphrag', 'system', 'user', 64))

    assert result == 'ok'
    assert len(calls) == 2


def test_knowledge_completer_uses_configured_model_timeout(monkeypatch, deployment_config):
    from types import SimpleNamespace

    from nexus_core.runtime import ModelChunk
    from nexus_worker import knowledge_index

    deployment_config("[knowledge]\ngraph_model_timeout_seconds = 120\n")
    seen = {}

    class Model:
        async def stream(self, request):
            yield ModelChunk('text', text='ok')
            yield ModelChunk('done', finish_reason='stop')

        async def close(self):
            pass

    class Lease:
        def reveal_for_call(self):
            return 'test-key'

    call = SimpleNamespace(model_name='test-model', options={'protocol': 'openai_chat_completions'}, lease=Lease())
    monkeypatch.setattr('nexus_platform.models.provider_settings.owner_model_call', lambda *args, **kwargs: call)

    def create(**kwargs):
        seen.update(kwargs)
        return Model()

    monkeypatch.setattr('nexus_runtimes.native.models.factory.create_model', create)

    assert asyncio.run(knowledge_index.knowledge_completer(
        None, uuid4(), uuid4(), uuid4(), 'knowledge.graphrag', 'system', 'user', 64)) == 'ok'
    assert seen['timeout'] == 120


def test_knowledge_completer_logs_empty_response_diagnostics(monkeypatch, caplog):
    from types import SimpleNamespace

    from nexus_core.runtime import ModelChunk, RuntimeFault
    from nexus_worker import knowledge_index
    from nexus_worker.model_routing import reset_process_cooldowns

    reset_process_cooldowns()

    class EmptyModel:
        async def stream(self, request):
            yield ModelChunk('reasoning', text='thinking without an answer')
            yield ModelChunk('done', finish_reason='length')

        async def close(self):
            pass

    class Lease:
        def reveal_for_call(self):
            return 'test-key'

    call = SimpleNamespace(model_name='reasoning-model', options={'protocol': 'openai_chat_completions'},
                           lease=Lease())
    monkeypatch.setattr('nexus_platform.models.provider_settings.owner_model_call', lambda *args, **kwargs: call)
    monkeypatch.setattr('nexus_runtimes.native.models.factory.create_model', lambda **kwargs: EmptyModel())

    with caplog.at_level('WARNING', logger='nexus_worker.knowledge_index'):
        with pytest.raises(RuntimeFault, match='model_output_exhausted'):
            asyncio.run(knowledge_index.knowledge_completer(
                None, uuid4(), uuid4(), uuid4(), 'knowledge.graphrag', 'system', 'user', 64))

    record = next(item for item in caplog.records if item.message == 'GraphRAG model returned empty text')
    assert record.model == 'reasoning-model'
    assert record.protocol == 'openai_chat_completions'
    assert record.finish_reason == 'length'
    assert record.reasoning_chars == len('thinking without an answer')
    assert record.diagnosis == 'output_budget_exhausted'


def test_knowledge_completer_keeps_empty_response_when_not_truncated(monkeypatch):
    from types import SimpleNamespace

    from nexus_core.runtime import ModelChunk, RuntimeFault
    from nexus_worker import knowledge_index

    class EmptyModel:
        async def stream(self, request):
            yield ModelChunk('reasoning', text='thinking without an answer')
            yield ModelChunk('done', finish_reason='stop')

        async def close(self):
            pass

    class Lease:
        def reveal_for_call(self):
            return 'test-key'

    call = SimpleNamespace(model_name='empty-model', options={'protocol': 'openai_chat_completions'}, lease=Lease())
    monkeypatch.setattr('nexus_platform.models.provider_settings.owner_model_call', lambda *args, **kwargs: call)
    monkeypatch.setattr('nexus_runtimes.native.models.factory.create_model', lambda **kwargs: EmptyModel())

    with pytest.raises(RuntimeFault, match='model_empty_response'):
        asyncio.run(knowledge_index.knowledge_completer(
            None, uuid4(), uuid4(), uuid4(), 'knowledge.graphrag', 'system', 'user', 64))


def test_knowledge_completer_marks_shared_profile_cooldown(monkeypatch):
    from types import SimpleNamespace

    from nexus_core.runtime import RuntimeFault
    from nexus_runtimes.native.models.errors import ModelFault
    from nexus_worker import knowledge_index
    from nexus_worker.model_routing import process_cooldowns, profile_route_key, reset_process_cooldowns
    from runtime_test_policy import policy

    reset_process_cooldowns()
    profile_id = uuid4()

    class LimitedModel:
        async def stream(self, request):
            raise ModelFault('model_rate_limited', retry_after=30)
            yield

        async def close(self):
            pass

    class Lease:
        def reveal_for_call(self):
            return 'test-key'

    call = SimpleNamespace(model_name='test-model', options={'protocol': 'openai_chat_completions'}, lease=Lease())
    monkeypatch.setattr('nexus_platform.models.provider_settings.owner_model_call', lambda *args, **kwargs: call)
    monkeypatch.setattr('nexus_runtimes.native.models.factory.create_model', lambda **kwargs: LimitedModel())
    monkeypatch.setattr(knowledge_index, '_background_policy',
                        lambda: policy(model_retries=0, retry_delay_seconds=0))

    with pytest.raises(RuntimeFault, match='model_rate_limited'):
        asyncio.run(knowledge_index.knowledge_completer(
            None, uuid4(), uuid4(), profile_id, 'knowledge.graphrag', 'system', 'user', 64))

    # The key is the same one used by configured_routing for an interactive Run with this profile.
    assert process_cooldowns().remaining(profile_route_key(profile_id)) > 0


def test_knowledge_embedder_retries_only_background_purposes(monkeypatch, deployment_config):
    from types import SimpleNamespace

    from nexus_worker import knowledge_index

    deployment_config("[knowledge]\ngraph_model_timeout_seconds = 120\n")

    class RawEmbedder:
        async def embed(self, texts):
            return [[1.0] for _ in texts]

        async def close(self):
            pass

    class Lease:
        def reveal_for_call(self):
            return 'test-key'

    raw = RawEmbedder()
    call = SimpleNamespace(model_name='embedding-model', options={'protocol': 'openai_chat_completions'}, lease=Lease())
    seen = []

    def create(**kwargs):
        seen.append(kwargs)
        return raw

    monkeypatch.setattr('nexus_runtimes.native.models.embeddings.create_embedder', create)

    assert knowledge_index._build_embedder((call, uuid4(), 'knowledge.query')) is raw
    wrapped = knowledge_index._build_embedder((call, uuid4(), 'knowledge.graphrag'))
    assert wrapped is not raw
    assert hasattr(wrapped, 'embed') and hasattr(wrapped, 'close')
    assert 'timeout' not in seen[0]
    assert seen[1]['timeout'] == 120


def test_graph_api_status_rebuild_and_browse(graph_env):
    from cryptography.fernet import Fernet
    from fastapi.testclient import TestClient
    from nexus_api.dependencies.platform import get_database_session, get_principal
    from nexus_api.main import app

    from pathlib import Path
    factory, tenant_id, owner, member, model = graph_env
    config = Path('configs/nexus.toml')  # the deployment key encrypts graph store credentials
    config.write_text(config.read_text() + f'\n[security]\ncredential_encryption_key = "{Fernet.generate_key().decode()}"\n'
                      '[model_network]\nprivate_host_allowlist = ["127.0.0.1"]\n')
    kb_id = make_graph_kb(factory, tenant_id, owner)
    for name, text in TEXTS.items():
        upload(factory, tenant_id, owner, kb_id, name, text.encode())
    drain(factory)
    run_builds(factory)

    def session():
        with factory() as db:
            yield db
    who = [OWNER]
    app.dependency_overrides[get_database_session] = session
    app.dependency_overrides[get_principal] = lambda: who[0]
    try:
        with TestClient(app) as client:
            path = f'/api/v1/tenants/{tenant_id}/knowledge'
            status = client.get(f'{path}/bases/{kb_id}/graph').json()
            assert status['enabled'] and status['ready']['entity_count'] == 4
            assert status['config']['mode'] == 'graphrag_light'
            assert status['history'][0]['id'] == status['ready']['id']
            assert status['history'][0]['progress']['events'][-1]['stage'] == 'done'
            listing = client.get(f'{path}/graph-stores').json()
            assert [item['id'] for item in listing['items']] == ['builtin']
            engines = {s['engine']: s for s in listing['engines']}
            assert engines['builtin']['status'] == 'available'
            assert (engines['neo4j']['status'], engines['neo4j']['verified']) == ('available', False)
            created = client.post(f'{path}/graph-stores', json={
                'name': 'Neo4j 测试', 'engine': 'neo4j',
                'connection_config': {'url': 'http://127.0.0.1:1', 'username': 'neo4j', 'password': 'secret-pass'}})
            assert created.status_code == 201 and created.json()['connection_config']['password'] == '******'
            probe = client.post(f"{path}/graph-stores/{created.json()['id']}/test").json()
            assert probe['ok'] is False and probe['code'] == 'connection_failed'
            assert client.post(f'{path}/graph-stores', json={'name': 'x', 'engine': 'builtin'}).status_code == 422
            assert client.delete(f"{path}/graph-stores/{created.json()['id']}").status_code == 204
            top = client.get(f'{path}/bases/{kb_id}/graph/overview').json()
            assert {n['name'] for n in top['nodes']} == {'甲公司', '张三', '乙产品', '丙团队'} and top['edges']
            named = client.get(f'{path}/bases/{kb_id}/graph/overview', params={'names': '张三', 'hops': 1}).json()
            assert {n['name'] for n in named['nodes']} == {'张三', '甲公司'}
            entities = client.get(f'{path}/bases/{kb_id}/graph/browse', params={
                'resource': 'entities', 'q': '甲', 'limit': 10}).json()
            assert entities['total'] == 1 and entities['items'][0]['name'] == '甲公司'
            relations = client.get(f'{path}/bases/{kb_id}/graph/browse', params={
                'resource': 'relations', 'limit': 10}).json()
            assert relations['total'] == 3
            assert {item['source'] for item in relations['items']} >= {'张三', '丙团队'}
            segments = client.get(f'{path}/bases/{kb_id}/graph/browse', params={
                'resource': 'segments', 'limit': 10}).json()
            assert segments['total'] >= 2
            assert {item['document_name'] for item in segments['items']} == {'公司.md', '产品.md'}
            communities = client.get(f'{path}/bases/{kb_id}/graph/browse', params={
                'resource': 'communities', 'limit': 10}).json()
            # graphrag_light intentionally has no community reports; the general mode test covers them below.
            assert communities['total'] == 0
            assert client.post(f'{path}/bases/{kb_id}/graph/rebuild').status_code == 202
    finally:
        app.dependency_overrides.clear()


def test_neo4j_store_speaks_the_http_transaction_api():
    """The Neo4j store is verified against a fake server only: request shape and row mapping."""
    import httpx
    from nexus_platform.knowledge.graph.neo4j import Neo4jError, Neo4jGraphStore

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        statement = body['statements'][0]
        seen.append((request.url.path, statement['statement'], statement['parameters']))
        if 'RETURN e.id AS id' in statement['statement']:
            columns = ['id', 'name', 'type', 'description', 'sources', 'degree']
            row = ['e1', '甲公司', '组织', '一家公司', json.dumps([['c1', 'v1']]), 2]
            return httpx.Response(200, json={'results': [{'columns': columns, 'data': [{'row': row}]}], 'errors': []})
        if 'boom' in statement['statement']:
            return httpx.Response(200, json={'results': [], 'errors': [{'code': 'Neo.ClientError', 'message': 'bad'}]})
        return httpx.Response(200, json={'results': [{'columns': [], 'data': []}], 'errors': []})

    store = Neo4jGraphStore({'url': 'http://neo4j.test:7474', 'username': 'u', 'password': 'p', 'database': 'kg'})
    store._client = httpx.AsyncClient(base_url='http://neo4j.test:7474', transport=httpx.MockTransport(handler))

    async def scenario():
        found = await store.entities('b1', ['e1'])
        assert [(e.name, e.type, e.versions, e.degree) for e in found] == [('甲公司', '组织', ('v1',), 2)]
        await store.delete('b1')
        with pytest.raises(Neo4jError) as error:
            await store.run('boom')
        assert error.value.code == 'Neo.ClientError'
        await store.close()
    asyncio.run(scenario())
    assert seen[0][0] == '/db/kg/tx/commit' and seen[0][2] == {'build': 'b1', 'ids': ['e1']}
    assert 'DETACH DELETE' in seen[1][1] and seen[1][2] == {'build': 'b1'}


def test_microsoft_graphrag_retrieval_endpoints_share_native_sources(graph_env, monkeypatch):
    from fastapi.testclient import TestClient
    from nexus_api.dependencies.platform import get_database_session, get_principal
    from nexus_api.main import app
    from nexus_platform.knowledge.graph import microsoft

    factory, tenant_id, owner, _, _ = graph_env
    monkeypatch.setattr(service, '_authorize_embedding', lambda *args: None)
    monkeypatch.setattr(service.graph_config.capabilities, 'require_available', lambda *_: None)
    with factory() as db, db.begin():
        kb_id = service.create_base(
            db, tenant_id, owner, name='Microsoft GraphRAG', visibility='tenant',
            indexing={'vector': False, 'keyword': False, 'wiki': False, 'graph': True},
            embedding_model_id=uuid4(), settings={'graph': {'mode': microsoft.MODE, 'model_id': str(uuid4())}},
        ).id

    first_id, _ = upload(factory, tenant_id, owner, kb_id, 'A.md', b'A depends on B.')
    second_id, _ = upload(factory, tenant_id, owner, kb_id, 'B.md', b'B provides authentication.')
    drain(factory)
    with factory() as db, db.begin():
        first = db.get(KnowledgeDocumentRecord, first_id)
        second = db.get(KnowledgeDocumentRecord, second_id)
        version_id = str(first.current_version_id)
        record = db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb_id))
        record.state = 'ready'
        record.version_ids = [version_id, str(second.current_version_id)]
        record.progress = {'dimension': 3, 'embedding_model_id': str(uuid4())}
        record.entity_count = 2

    class Embedder:
        async def embed(self, texts):
            assert texts == ['dependencies']
            return [[0.1, 0.2, 0.3]]

        async def close(self):
            pass

    async def embedder(*args):
        return Embedder()

    monkeypatch.setattr(graph_search.embedding, 'aembedder', embedder)
    monkeypatch.setattr(microsoft, 'context', lambda *_: (
        'A depends on B.', [{'id': 'unit', 'document_id': version_id, 'text': 'A depends on B.'}],
    ))

    def session():
        with factory() as db:
            yield db

    app.dependency_overrides[get_database_session] = session
    app.dependency_overrides[get_principal] = lambda: OWNER
    try:
        client = TestClient(app)
        path = f'/api/v1/tenants/{tenant_id}/knowledge'
        status = client.get(f'{path}/bases/{kb_id}/graph')
        assert status.status_code == 200, status.text
        assert status.json()['ready'] is None and '产物缺失' in status.json()['artifact_error']
        for params in ({}, {'names': 'A'}):
            overview = client.get(f'{path}/bases/{kb_id}/graph/overview', params=params)
            assert overview.status_code == 409, overview.text
        result = client.post(f'{path}/search', json={'query': 'dependencies', 'kb_ids': [str(kb_id)]})
        assert result.status_code == 200, result.text
        assert result.json()['items'][0]['channels'] == {'graph': 1}
        result = client.post(f'{path}/bases/{kb_id}/hybrid-search', json={'query_text': 'dependencies'})
        assert result.status_code == 200, result.text
        assert result.json()['data'][0]['knowledge_id'] == str(first_id)
        restricted = client.post(f'{path}/bases/{kb_id}/hybrid-search', json={
            'query_text': 'dependencies', 'knowledge_ids': [str(first_id)],
        })
        assert restricted.status_code == 200, restricted.text
        assert restricted.json()['data'] == []
        assert restricted.json()['degraded'][0]['reason'] == 'graph_scope_unavailable'
    finally:
        app.dependency_overrides.clear()

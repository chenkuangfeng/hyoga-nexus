"""Content-addressed GraphRAG extraction batches (openspec 2026-12-13-graphrag-batch-cache)."""
import asyncio

from sqlalchemy import select

from nexus_core.platform import new_id, utc_now
from nexus_platform.knowledge.graph import batches
from nexus_platform.persistence.models import (GraphBatchCacheRecord, GraphBuildBatchRecord, GraphBuildRecord,
                                               KnowledgeBaseRecord, TenantRecord, UserRecord)

from test_platform import database  # noqa: F401 (pytest fixture)


def _fingerprint() -> str:
    return 'f' * 64


def test_plan_batches_groups_by_version_and_splits_in_ordinal_order():
    rows = [
        ('c1', 'v1', 0, 'a' * 64),
        ('c2', 'v1', 1, 'b' * 64),
        ('c3', 'v1', 2, 'c' * 64),
        ('c4', 'v2', 0, 'd' * 64),
    ]
    planned = batches.plan_batches(rows, 2, _fingerprint())
    assert [item.chunk_ids for item in planned] == [('c1', 'c2'), ('c3',), ('c4',)]
    assert [item.batch_no for item in planned] == [0, 1, 2]
    assert [item.content_hashes for item in planned] == [
        ('a' * 64, 'b' * 64), ('c' * 64,), ('d' * 64,),
    ]


def test_batch_key_is_content_addressed_and_order_insensitive():
    first = batches.batch_key(['a' * 64, 'b' * 64], _fingerprint())
    reordered = batches.batch_key(['b' * 64, 'a' * 64], _fingerprint())
    changed = batches.batch_key(['a' * 64, 'c' * 64], _fingerprint())
    assert first == reordered
    assert first != changed
    assert len(first) == 64


def _seed(factory):
    now = utc_now()
    user = UserRecord(id=new_id(), display_name='Owner', status='active', must_change_password=False,
                      preferences={}, is_platform_admin=False, created_at=now)
    tenant = TenantRecord(id=new_id(), name='Tenant', kind='enterprise', status='active',
                          created_by=user.id, created_at=now, updated_at=now)
    kb = KnowledgeBaseRecord(id=new_id(), tenant_id=tenant.id, name='KB', description='', kb_type='document',
                             ownership='personal', visibility='private', indexing={'graph': True},
                             chunk_size=800, chunk_overlap=120, settings={}, status='active', pinned=False,
                             created_by=user.id, created_at=now, updated_at=now)
    build = GraphBuildRecord(id=new_id(), tenant_id=tenant.id, kb_id=kb.id, mode='microsoft_graphrag',
                             store='builtin', state='pending', stage='', progress={}, version_ids=[], attempts=0,
                             available_at=now, created_by=user.id, created_at=now, updated_at=now)
    with factory() as db, db.begin():
        db.add(user)
        db.flush()
        db.add(tenant)
        db.flush()
        db.add(kb)
        db.flush()
        db.add(build)
    return tenant, kb, build


def test_ensure_build_batches_resumes_done_and_retries_failed(database):
    tenant, kb, build = _seed(database)
    planned = batches.plan_batches(
        [('c1', 'v1', 0, 'a' * 64), ('c2', 'v1', 1, 'b' * 64)], 1, _fingerprint())
    created = batches.ensure_build_batches(database, build.id, planned)
    assert [item.state for item in created] == ['pending', 'pending']
    batches.mark_batch(database, created[0].record_id, 'running')
    batches.mark_batch(database, created[0].record_id, 'done')
    batches.mark_batch(database, created[1].record_id, 'failed', error_code='model_empty_response')

    resumed = batches.ensure_build_batches(database, build.id, planned)
    assert [item.state for item in resumed] == ['done', 'pending']
    assert [item.record_id for item in resumed] == [item.record_id for item in created]
    with database() as db:
        states = list(db.scalars(select(GraphBuildBatchRecord.state).order_by(GraphBuildBatchRecord.batch_no)))
        attempts = list(db.scalars(select(GraphBuildBatchRecord.attempts).order_by(GraphBuildBatchRecord.batch_no)))
    assert states == ['done', 'pending']
    assert attempts == [1, 0]


def test_ensure_build_batches_rebuilds_changed_plan(database):
    tenant, kb, build = _seed(database)
    first = batches.ensure_build_batches(
        database, build.id, batches.plan_batches([('c1', 'v1', 0, 'a' * 64)], 10, _fingerprint()))
    second = batches.ensure_build_batches(
        database, build.id, batches.plan_batches([('c1', 'v1', 0, 'b' * 64)], 10, _fingerprint()))
    assert first[0].batch_key != second[0].batch_key
    with database() as db:
        rows = list(db.scalars(select(GraphBuildBatchRecord).where(GraphBuildBatchRecord.build_id == build.id)))
    assert len(rows) == 1 and str(rows[0].id) == str(second[0].record_id)


def test_batch_cache_round_trip_and_corruption_is_a_miss(database, tmp_path):
    tenant, kb, _ = _seed(database)
    cache = batches.BatchCache(database, tenant.id, kb.id, root=tmp_path / 'cache')
    key = 'a' * 64
    items = [{'slot': 0, 'content_hash': 'b' * 64, 'entities': [{'title': 'A'}], 'relationships': []}]

    async def exercise():
        assert await cache.load(key) is None
        await cache.save(key, items, prompt_tokens=10, completion_tokens=5)
        payload = await cache.load(key)
        assert payload == {'format': batches.BATCH_FORMAT, 'items': items}
        with database() as db:
            row = db.scalar(select(GraphBatchCacheRecord).where(GraphBatchCacheRecord.batch_key == key))
            ref = row.result_ref
            assert (row.prompt_tokens, row.completion_tokens, row.item_count) == (10, 5, 1)
        (cache.root / ref).write_bytes(b'broken')
        assert await cache.load(key) is None
        with database() as db:
            assert db.scalar(select(GraphBatchCacheRecord).where(GraphBatchCacheRecord.batch_key == key)) is None

    asyncio.run(exercise())


def test_batch_cache_temporary_name_stays_short(tmp_path):
    path = tmp_path / ('a' * 64) / ('b' * 64 + '-' + 'c' * 16 + '.json.gz')
    temporary = batches._temporary_path(path)
    assert temporary.parent == path.parent
    assert len(temporary.name) <= 24

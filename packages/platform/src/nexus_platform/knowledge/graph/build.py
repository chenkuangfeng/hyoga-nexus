"""Graph builds (openspec 2026-11-06-knowledge-base K2.2–K2.5).

A build row is both the job and its result. The worker claims due builds and runs the stages:

1. ``extract``: for every chunk of the current document versions, the per-chunk extraction is read from the
   cache or produced by the model (creator's key) and cached. A rebuild after a document change therefore calls
   the model only for new text.
2. ``merge``: conservative merge into one graph (`nexus_knowledge.graph.merge`).
3. ``communities`` + ``reports`` (``graphrag_general``): Louvain communities, one report per community.
4. ``write``: the graph store persists the build.
5. ``index``: entities, relations and community reports are added to the knowledge base's vector index (a
   second collection, ``g`` + base id) so search finds them by keywords and, when the base has an embedding
   model, by meaning.
6. The build becomes ``ready`` and older builds are superseded and deleted. Until then the previous ready
   build stays searchable; a failed build never changes what is visible.

Bounds: at most :data:`MAX_CHUNKS` chunks per build (reported in ``progress.truncated``), at most
:data:`MAX_REPORTS` community reports. Errors retry with backoff, then the build fails with the reason.
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from nexus_core.platform import new_id, utc_now
from nexus_knowledge import capabilities
from nexus_knowledge.graph import community as community_rules
from nexus_knowledge.graph import extract, merge
from nexus_knowledge.index import IndexRow
from nexus_knowledge.text import tokenize
from nexus_platform.knowledge.hashing import text_hash
from nexus_platform.configuration import knowledge_settings
from nexus_platform.errors import NotFound, PlatformError
from nexus_platform.knowledge import embedding, stores
from nexus_platform.persistence.models import (GraphBuildRecord, GraphBuildBatchRecord, GraphStoreRecord,
                                               GraphExtractionCacheRecord, KnowledgeBaseRecord,
                                               KnowledgeChunkRecord, KnowledgeDocumentRecord,
                                               KnowledgeDocumentVersionRecord, BackgroundJobRecord)
from . import config as graph_config
from . import batches
from . import microsoft
from . import llm
from .store import CommunityOut, EntityOut, GraphStore, RelationOut, SqlGraphStore, WrittenGraph, assign_ids

logger = logging.getLogger(__name__)

MAX_CHUNKS = 2000
MAX_REPORTS = 50
DEFERRED_RETRY = timedelta(seconds=30)
LEASE = timedelta(minutes=10)
HEARTBEAT_SECONDS = 60
CANCEL_POLL_SECONDS = 2.0
MAX_ATTEMPTS = 3
BACKOFF = (60, 300)
EMBED_BATCH = 32
INTERRUPTED = 'GraphRAG build interrupted; retrying'
INTERRUPTED_TOO_OFTEN = 'GraphRAG build interrupted repeatedly'
EVENT_LIMIT = 12


def graph_collection(kb_id: str) -> str:
    return 'g' + kb_id.replace('-', '').lower()


def schedule(db: Session, kb: KnowledgeBaseRecord, user_id: UUID, *, delay: timedelta = timedelta(0),
             message: str | None = None) -> GraphBuildRecord | None:
    """Queue a build when the base indexes a graph; at most one pending build per base (it is pushed back).

    Called in the caller's transaction when documents change. Returns None for bases without a graph.
    """
    if not kb.indexing.get('graph'):
        return None
    try:
        config = graph_config.parse(kb.settings, require_available=False)
    except ValueError:
        return None
    now = utc_now()
    pending = db.scalar(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb.id,
                                                       GraphBuildRecord.state == 'pending'))
    if pending is not None:
        pending.available_at, pending.updated_at = now + delay, now
        pending.mode, pending.store = config.mode, config.store
        pending.progress = _with_event(pending.progress, pending.stage,
                                       message or ('文档已变更，构建已立即排队' if not delay
                                                   else '文档仍在处理，构建已顺延'))
        _enqueue_background(db, pending)
        return pending
    build = GraphBuildRecord(id=new_id(), tenant_id=kb.tenant_id, kb_id=kb.id, mode=config.mode, store=config.store,
                             state='pending', stage='', progress=_with_event({}, '', message or '构建已加入队列'),
                             version_ids=[], attempts=0,
                             available_at=now + delay, created_by=kb.created_by, created_at=now, updated_at=now)
    db.add(build)
    _enqueue_background(db, build)
    return build


def schedule_after_change(db: Session, kb: KnowledgeBaseRecord, user_id: UUID, *,
                          message: str = '文档内容已变更，旧构建已取消，正在按最新内容重建') -> GraphBuildRecord | None:
    """Cancel a running snapshot and make the pending build due immediately."""
    cancel_running(db, kb.id, message='文档内容已变更，旧构建已取消')
    return schedule(db, kb, user_id, delay=timedelta(0), message=message)


def cancel_running(db: Session, kb_id: UUID, *,
                   message: str = '文档内容已变更，旧构建已取消') -> list[UUID]:
    """Cancel running builds and their unified jobs without touching a queued latest build."""
    rows = list(db.scalars(select(GraphBuildRecord).where(
        GraphBuildRecord.kb_id == kb_id, GraphBuildRecord.state == 'running').with_for_update()))
    return _cancel_rows(db, rows, message)


def cancel_unfinished(db: Session, kb_id: UUID, *,
                      message: str = '知识库正在删除，构建已取消') -> list[UUID]:
    """Cancel every pending or running build, used when the whole base is removed."""
    rows = list(db.scalars(select(GraphBuildRecord).where(
        GraphBuildRecord.kb_id == kb_id,
        GraphBuildRecord.state.in_(('pending', 'running'))).with_for_update()))
    return _cancel_rows(db, rows, message)


def _cancel_rows(db: Session, rows: list[GraphBuildRecord], message: str) -> list[UUID]:
    now = utc_now()
    cancelled: list[UUID] = []
    for build in rows:
        build.state, build.stage, build.error = 'cancelled', 'cancelled', None
        build.progress = _with_event(build.progress, 'cancelled', message)
        build.updated_at = now
        _cancel_background(db, build.id)
        cancelled.append(build.id)
    return cancelled


def _cancel_background(db: Session, build_id: UUID) -> None:
    """Mirror domain cancellation into the unified scheduler, including running jobs."""
    from nexus_platform.jobs.repository import cancel_row

    for job in db.scalars(select(BackgroundJobRecord).where(
            BackgroundJobRecord.resource_kind == 'graph_build',
            BackgroundJobRecord.resource_id == str(build_id),
            BackgroundJobRecord.state.in_(('pending', 'running'))).with_for_update()):
        cancel_row(job)


def _enqueue_background(db: Session, build: GraphBuildRecord) -> None:
    from nexus_platform.jobs import JobSpec, enqueue
    enqueue(db, JobSpec(
        kind='knowledge.graph.build', lane='graph',
        payload={'build_id': str(build.id), 'kb_id': str(build.kb_id)},
        run_at=build.available_at, tenant_id=build.tenant_id, dedupe_key=f'graph-build:{build.id}',
        max_attempts=MAX_ATTEMPTS, resource_kind='graph_build', resource_id=str(build.id),
    ))


def store_for(factory: sessionmaker[Session], store: str, tenant_id: UUID | None = None) -> GraphStore:
    """The graph store a base writes to: ``builtin`` or a registered store of the same space."""
    if store == 'builtin':
        return SqlGraphStore(factory)
    try:
        store_id = UUID(store)
    except ValueError:
        raise ValueError('unknown graph store') from None
    with factory() as db:
        row = db.get(GraphStoreRecord, store_id)
        if row is None or (tenant_id is not None and row.tenant_id != tenant_id):
            raise NotFound('Graph store not found')
        engine, config = row.engine, stores.reveal_config(row.id, row.connection_config)
    capabilities.require_available('graph_store', engine)
    if engine == 'neo4j':
        from .neo4j import Neo4jGraphStore
        return Neo4jGraphStore(config)
    raise NotImplementedError(f'graph store engine {engine} has no implementation')


def claim(factory: sessionmaker[Session], limit: int = 1) -> list[UUID]:
    now = utc_now()
    with factory() as db, db.begin():
        rows = db.scalars(select(GraphBuildRecord).where(
            GraphBuildRecord.state.in_(('pending', 'running')), GraphBuildRecord.available_at <= now)
            .order_by(GraphBuildRecord.available_at).limit(limit).with_for_update(skip_locked=True)).all()
        for build in rows:
            if build.state == 'running':
                # The lease expired before the previous worker reported a result. Keep the build id so native and
                # database extraction caches still apply, but count the interrupted attempt against the limit.
                build.attempts += 1
                build.stage, build.error = 'recovering', INTERRUPTED
                build.progress = {**_with_event(build.progress, 'recovering', '检测到上次执行中断，正在恢复',
                                                recovered=True), 'recovered': True}
            else:
                build.attempts += 1
                build.progress = _with_event(build.progress, build.stage, '构建开始执行')
            build.state, build.available_at, build.updated_at = 'running', now + LEASE, now
        return [b.id for b in rows]


async def run_due(factory: sessionmaker[Session], limit: int = 1) -> int:
    ids = claim(factory, limit)
    for build_id in ids:
        await run_build(factory, build_id)
    return len(ids)


def _event_message(stage: str, progress: dict[str, Any]) -> str:
    done, total = progress.get('done'), progress.get('total')
    if stage == 'extract' and isinstance(done, int) and isinstance(total, int) and total > 0:
        return f'已处理 {done}/{total} 个分段'
    if stage == 'extract' and isinstance(total, int) and total > 0:
        return f'已提交 {total} 个分段，等待原生管线完成'
    if stage == 'reports' and isinstance(done, int) and isinstance(total, int) and total > 0:
        return f'已生成 {done}/{total} 个社区报告'
    return {
        '': '构建已加入队列',
        'recovering': '正在恢复构建',
        'merge': '正在合并实体与关系',
        'communities': '正在发现社区',
        'reports': '正在生成社区报告',
        'write': '正在写入图谱',
        'index': '正在建立图谱索引',
        'done': '图谱构建完成',
        'failed': '构建失败',
        'cancelled': '构建已取消',
    }.get(stage, '阶段更新')


def _append_event(progress: Any, stage: str, message: str, **fields: Any) -> list[dict[str, Any]]:
    """Append one bounded audit-friendly progress entry without exposing prompts or outputs."""
    existing = progress.get('events') if isinstance(progress, dict) else None
    events = [item for item in existing if isinstance(item, dict)][-EVENT_LIMIT + 1:] if isinstance(existing, list) else []
    event: dict[str, Any] = {'at': utc_now().isoformat(), 'stage': stage, 'message': message}
    for key in ('done', 'total', 'cache_hits', 'model_calls', 'truncated', 'recovered', 'entity_count', 'relation_count',
                'community_count', 'heartbeat_at'):
        value = fields.get(key)
        if value is not None:
            event[key] = value
    return [*events, event]


def _with_event(progress: Any, stage: str, message: str, **fields: Any) -> dict[str, Any]:
    value = dict(progress) if isinstance(progress, dict) else {}
    value['events'] = _append_event(value, stage, message, **fields)
    return value


def _progress(factory, build_id: UUID, stage: str, **progress) -> None:
    fields = dict(progress)
    message = fields.pop('message', None) or _event_message(stage, fields)
    with factory() as db, db.begin():
        build = db.get(GraphBuildRecord, build_id)
        if build is not None and build.state in ('pending', 'running'):
            value = {**(build.progress or {}), **fields}
            build.stage, build.progress = stage, _with_event(value, stage, message, **fields)
            build.available_at, build.updated_at = utc_now() + LEASE, utc_now()


async def run_build(factory: sessionmaker[Session], build_id: UUID) -> str:
    heartbeat = None
    work: asyncio.Task | None = None
    watcher: asyncio.Task | None = None
    cancel_state = {'requested': False}
    try:
        if _exhausted(factory, build_id):
            await _cleanup_terminal(factory, build_id)
            return 'failed'
        heartbeat = asyncio.create_task(_heartbeat(factory, build_id))
        work = asyncio.create_task(_build(factory, build_id))
        watcher = asyncio.create_task(_watch_build_cancellation(factory, build_id, work, cancel_state))
        await work
        return 'ready'
    except _Cancelled:
        with factory() as db, db.begin():
            build = db.get(GraphBuildRecord, build_id)
            if build is not None and build.state in ('running', 'cancelled'):
                build.state, build.stage, build.updated_at = 'cancelled', 'cancelled', utc_now()
                build.progress = _with_event(build.progress, 'cancelled', '构建已取消')
        await _cleanup_terminal(factory, build_id)
        return 'cancelled'
    except _Deferred:
        with factory() as db, db.begin():
            build = db.get(GraphBuildRecord, build_id)
            if build is not None and build.state == 'running':
                build.state, build.available_at, build.updated_at = 'pending', utc_now() + DEFERRED_RETRY, utc_now()
                build.progress = _with_event(build.progress, build.stage, '文档仍在索引，构建稍后重试')
        return 'pending'
    except asyncio.CancelledError:
        if work is not None and not work.done():
            work.cancel()
            with suppress(asyncio.CancelledError):
                await work
        if cancel_state['requested']:
            with factory() as db, db.begin():
                build = db.get(GraphBuildRecord, build_id)
                if build is not None and build.state in ('running', 'cancelled'):
                    build.state, build.stage, build.updated_at = 'cancelled', 'cancelled', utc_now()
                    build.progress = _with_event(build.progress, 'cancelled', '构建已取消')
            await _cleanup_terminal(factory, build_id)
            return 'cancelled'
        # A graceful worker shutdown must not leave the build waiting for the full lease. Native build() removes
        # partial output on its next start while retaining its cache.
        with factory() as db, db.begin():
            build = db.get(GraphBuildRecord, build_id)
            if build is not None and build.state == 'running':
                build.state, build.stage, build.error = 'pending', 'recovering', INTERRUPTED
                build.available_at, build.updated_at = utc_now(), utc_now()
                build.progress = _with_event(build.progress, 'recovering', 'worker 停止，构建等待恢复')
        raise
    except Exception as exc:
        message = f'{type(exc).__name__}: {exc}'[:1000]
        logger.warning('graph build failed', extra={'build_id': str(build_id), 'error': type(exc).__name__})
        terminal = False
        with factory() as db, db.begin():
            build = db.get(GraphBuildRecord, build_id)
            if build is None:
                return 'missing'
            if build.state != 'running':
                state, terminal = build.state, build.state in ('failed', 'cancelled')
            else:
                build.error, build.updated_at = message, utc_now()
                if build.attempts >= MAX_ATTEMPTS or isinstance(exc, PERMANENT):
                    build.state, build.stage = 'failed', 'failed'
                    build.progress = _with_event(build.progress, 'failed', f'构建失败：{message}'[:500])
                    state, terminal = 'failed', True
                else:
                    build.state = 'pending'
                    build.available_at = utc_now() + timedelta(
                        seconds=BACKOFF[min(build.attempts - 1, len(BACKOFF) - 1)])
                    build.progress = _with_event(build.progress, build.stage, '构建失败，等待自动重试')
                    state = 'pending'
        if terminal:
            await _cleanup_terminal(factory, build_id)
        return state
    finally:
        if watcher is not None:
            watcher.cancel()
            with suppress(asyncio.CancelledError):
                await watcher
        if work is not None and not work.done():
            work.cancel()
            with suppress(asyncio.CancelledError):
                await work
        if heartbeat is not None:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat


# Configuration, authorization and wiring errors do not heal by retrying.
PERMANENT = (ValueError, PlatformError, LookupError, NotImplementedError)


class GraphBuildTimeout(RuntimeError):
    """The whole Microsoft GraphRAG build exceeded its configured overall timeout."""


async def _run_with_build_timeout(seconds: int, awaitable):
    """Bound one native GraphRAG build; ``0`` leaves it unbounded but still cancellable."""
    if not seconds:
        return await awaitable
    deadline = asyncio.timeout(seconds)
    try:
        async with deadline:
            return await awaitable
    except TimeoutError:
        if not deadline.expired():
            raise
        raise GraphBuildTimeout(
            f'GraphRAG 构建超过 {seconds} 秒；请提高 [knowledge].graph_build_timeout_seconds，或设为 0 关闭整体超时'
        ) from None


class _Cancelled(Exception):
    pass


class _Deferred(Exception):
    """Documents of the base are still being indexed; build later so the graph sees all their chunks."""


def _exhausted(factory, build_id: UUID) -> bool:
    """Fail a reclaimed build before doing more paid work once its interruption limit is reached."""
    with factory() as db, db.begin():
        build = db.get(GraphBuildRecord, build_id)
        if build is None or build.state != 'running' or build.attempts <= MAX_ATTEMPTS:
            return False
        build.state, build.stage, build.error = 'failed', 'failed', INTERRUPTED_TOO_OFTEN
        build.progress = _with_event(build.progress, 'failed', '连续中断次数达到上限，停止重试')
        build.updated_at = utc_now()
        return True


def _build_state(factory, build_id: UUID) -> str | None:
    with factory() as db:
        return db.scalar(select(GraphBuildRecord.state).where(GraphBuildRecord.id == build_id))


def _ensure_running(factory, build_id: UUID) -> None:
    """Stop a superseded build before it starts another expensive stage or model call."""
    if _build_state(factory, build_id) != 'running':
        raise _Cancelled()


async def _watch_build_cancellation(factory, build_id: UUID, work: asyncio.Task,
                                    state: dict[str, bool]) -> None:
    """Abort the work task when another request cancels the build, including during a model call."""
    while not work.done():
        await asyncio.sleep(CANCEL_POLL_SECONDS)
        if work.done():
            return
        try:
            cancelled = _build_state(factory, build_id) == 'cancelled'
        except Exception:
            logger.warning('graph build cancellation check failed', extra={'build_id': str(build_id)}, exc_info=True)
            continue
        if cancelled:
            state['requested'] = True
            work.cancel()
            return


async def _heartbeat(factory, build_id: UUID) -> None:
    """Renew a running build's lease until it finishes or leaves ``running``."""
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            now = utc_now()
            with factory() as db, db.begin():
                build = db.get(GraphBuildRecord, build_id)
                if build is None or build.state != 'running':
                    return
                build.available_at, build.updated_at = now + LEASE, now
        except Exception:
            logger.warning('graph build lease renewal failed', extra={'build_id': str(build_id)}, exc_info=True)
            return


def _current(factory, build_id: UUID):
    """The build, its base and the chunks of the base's current document versions (id, version, text)."""
    with factory() as db:
        build = db.get(GraphBuildRecord, build_id)
        kb = db.get(KnowledgeBaseRecord, build.kb_id) if build else None
        if build is None or kb is None or kb.status != 'active' or build.state not in ('pending', 'running'):
            raise _Cancelled()
        if not kb.indexing.get('graph'):
            raise _Cancelled()
        config = graph_config.parse(kb.settings)
        if build.mode != config.mode:
            raise _Cancelled()
        if db.scalar(select(KnowledgeDocumentVersionRecord.id).where(
                KnowledgeDocumentVersionRecord.kb_id == kb.id,
                KnowledgeDocumentVersionRecord.state.in_(('pending', 'parsed', 'embedded'))).limit(1)) is not None:
            raise _Deferred()
        rows = db.execute(select(KnowledgeChunkRecord.id, KnowledgeChunkRecord.version_id,
                                 KnowledgeChunkRecord.content, KnowledgeChunkRecord.ordinal,
                                 KnowledgeChunkRecord.content_hash).join(
            KnowledgeDocumentRecord, KnowledgeDocumentRecord.current_version_id == KnowledgeChunkRecord.version_id)
            .where(KnowledgeDocumentRecord.kb_id == kb.id, KnowledgeDocumentRecord.status == 'active',
                   KnowledgeChunkRecord.parent_id.is_(None))
            .order_by(KnowledgeChunkRecord.version_id, KnowledgeChunkRecord.ordinal)).all()
        return build, kb, config, [(str(c), str(v), text, ordinal, content_hash or text_hash(text))
                                   for c, v, text, ordinal, content_hash in rows]


async def _build(factory, build_id: UUID) -> None:
    build, kb, config, chunks = _current(factory, build_id)
    tenant_id, owner_id, kb_id, mode = kb.tenant_id, kb.created_by, kb.id, config.mode
    if mode == microsoft.MODE:
        await _build_microsoft(factory, build, kb, config, chunks)
        return
    truncated = len(chunks) > MAX_CHUNKS
    chunks = chunks[:MAX_CHUNKS]
    model_key = str(config.model_id)

    # 1. extract (cached per chunk)
    extractions: list[tuple[merge.Source, extract.Extraction]] = []
    fresh = 0
    for index, (chunk_id, version_id, text, _ordinal, _content_hash) in enumerate(chunks):
        if index % 10 == 0:
            _ensure_running(factory, build_id)
        key = extract.cache_key(text, config.schema, model_key, mode)
        with factory() as db:
            cached = db.scalar(select(GraphExtractionCacheRecord.result).where(
                GraphExtractionCacheRecord.kb_id == kb_id, GraphExtractionCacheRecord.cache_key == key))
        if cached is not None:
            result = extract.Extraction.from_json(cached)
        else:
            _ensure_running(factory, build_id)
            reply = await llm.complete(factory, tenant_id, owner_id, config.model_id, 'knowledge.graph',
                                       extract.SYSTEM_PROMPT, extract.build_user_message(text, config.schema), 2000)
            result = extract.parse_extraction(reply, config.schema)
            with factory() as db, db.begin():
                if db.scalar(select(GraphExtractionCacheRecord.id).where(
                        GraphExtractionCacheRecord.kb_id == kb_id, GraphExtractionCacheRecord.cache_key == key)) is None:
                    db.add(GraphExtractionCacheRecord(id=new_id(), kb_id=kb_id, cache_key=key,
                                                      result=result.to_json(), created_at=utc_now()))
            fresh += 1
        extractions.append((merge.Source(chunk_id, version_id), result))
        if index % 5 == 4 or index == len(chunks) - 1:
            _progress(factory, build_id, 'extract', done=index + 1, total=len(chunks), model_calls=fresh,
                      truncated=truncated)

    # 2-3. merge, communities, reports
    _ensure_running(factory, build_id)
    _progress(factory, build_id, 'merge')
    graph = merge.merge(extractions)
    communities, reports = [], []
    if mode == 'graphrag_general':
        _progress(factory, build_id, 'communities')
        found = community_rules.detect(graph)
        found.sort(key=lambda c: (c.level, -len(c.members)))
        for number, item in enumerate(found[:MAX_REPORTS]):
            _ensure_running(factory, build_id)
            reply = await llm.complete(factory, tenant_id, owner_id, config.model_id, 'knowledge.graph',
                                       community_rules.REPORT_PROMPT, community_rules.build_report_message(graph, item), 1200)
            title, summary = community_rules.parse_report(reply)
            if summary:
                communities.append(item)
                reports.append((title, summary))
            _progress(factory, build_id, 'reports', done=number + 1, total=min(len(found), MAX_REPORTS))
    written = assign_ids(graph, communities, reports)

    # 4. write, 5. index
    _ensure_running(factory, build_id)
    _progress(factory, build_id, 'write')
    graph_store = store_for(factory, config.store, tenant_id)
    try:
        await graph_store.write(str(build_id), str(kb_id), written)
    finally:
        await graph_store.close()
    _progress(factory, build_id, 'index')
    await _index(factory, build_id, written)

    # 6. activate
    versions = sorted({version_id for _, version_id, *_ in chunks})
    superseded: list[UUID] = []
    with factory() as db, db.begin():
        current = db.get(GraphBuildRecord, build_id)
        if current is None or current.state != 'running':
            raise _Cancelled()
        ready = list(db.scalars(select(GraphBuildRecord).where(
            GraphBuildRecord.kb_id == kb_id, GraphBuildRecord.state == 'ready', GraphBuildRecord.id != build_id)))
        if any(old.created_at > current.created_at for old in ready):
            raise _Cancelled()
        for old in ready:
            old.state, old.updated_at = 'superseded', utc_now()
            superseded.append(old.id)
        current.state, current.stage, current.error, current.version_ids = 'ready', 'done', None, versions
        current.entity_count, current.relation_count = len(written.entities), len(written.relations)
        current.community_count, current.updated_at = len(written.communities), utc_now()
        current.progress = _with_event(current.progress, 'done', '图谱构建完成', entity_count=current.entity_count,
                                       relation_count=current.relation_count, community_count=current.community_count)
    for old_id in superseded:
        await _drop(factory, kb_id, old_id, config.store, tenant_id)


async def _build_microsoft(factory, build, kb, config, chunks) -> None:
    model_id = kb.embedding_model_id
    if model_id is None:
        raise ValueError('Microsoft GraphRAG needs an embedding model')
    # Empty parent chunks are not written as GraphRAG text units, so they must not enter a batch either.
    chunks = [item for item in chunks if item[2].strip()]
    _progress(factory, build.id, 'extract', total=len(chunks), cache_hits=0, model_calls=0)
    client = await embedding.aembedder(factory, kb.tenant_id, kb.created_by, model_id, 'knowledge.graphrag')

    fingerprint = batches.extraction_fingerprint(config)
    planned = batches.plan_batches(
        [(chunk_id, version_id, ordinal, content_hash) for chunk_id, version_id, _text, ordinal, content_hash in chunks],
        config.batch_size, fingerprint,
    )
    plans = batches.ensure_build_batches(factory, build.id, planned)
    cache = batches.BatchCache(factory, kb.tenant_id, kb.id)

    def mark(record_id, state, *, error_code=None, error_message=None):
        batches.mark_batch(factory, record_id, state, error_code=error_code, error_message=error_message)

    def progress(**fields):
        _progress(factory, build.id, 'extract', **fields)

    def ensure_running() -> None:
        _ensure_running(factory, build.id)

    extractor = microsoft.BatchExtractor(plans=plans, cache=cache, mark_batch=mark, progress=progress,
                                         check_cancelled=ensure_running)

    async def complete(system: str, prompt: str) -> str:
        ensure_running()
        return await llm.complete(factory, kb.tenant_id, kb.created_by, config.model_id,
                                  'knowledge.graphrag', system, prompt, config.max_tokens,
                                  config.reasoning_effort)

    async def embed_texts(texts: list[str]) -> list[list[float]]:
        ensure_running()
        return await client.embed(texts)

    try:
        counts = await _run_with_build_timeout(
            knowledge_settings().graph_build_timeout_seconds,
            microsoft.build(microsoft.directory(kb.tenant_id, kb.id, build.id),
                            [(chunk_id, version_id, text) for chunk_id, version_id, text, *_ in chunks],
                            complete, embed_texts, config.schema.entity_types,
                            config.cache_type, config.language, config.concurrent_requests, extractor),
        )
    finally:
        await client.close()

    with factory() as db, db.begin():
        base = db.get(KnowledgeBaseRecord, kb.id, with_for_update=True)
        current = db.get(GraphBuildRecord, build.id, with_for_update=True)
        if current is None or current.state != 'running':
            raise _Cancelled()
        if (base is None or base.status != 'active' or not base.indexing.get('graph')
                or base.settings.get('graph') != kb.settings.get('graph') or base.embedding_model_id != model_id):
            raise _Cancelled()
        ready = db.scalars(select(GraphBuildRecord).where(
            GraphBuildRecord.kb_id == kb.id, GraphBuildRecord.state == 'ready')).all()
        if any(old.created_at > current.created_at for old in ready):
            raise _Cancelled()
        for old in ready:
            old.state, old.updated_at = 'superseded', utc_now()
        current.state, current.stage, current.error, current.updated_at = 'ready', 'done', None, utc_now()
        current.version_ids = sorted({version_id for _, version_id, text, *_ in chunks if text.strip()})
        current.entity_count, current.relation_count = counts['entities'], counts['relationships']
        current.community_count = counts['communities']
        current.progress = _with_event(current.progress, 'done', 'GraphRAG 构建完成', entity_count=current.entity_count,
                                       relation_count=current.relation_count, community_count=current.community_count)
        batch_states = list(db.scalars(select(GraphBuildBatchRecord.state).where(
            GraphBuildBatchRecord.build_id == current.id)))
        current.progress.update({
            'dimension': counts['dimension'], 'embedding_model_id': str(model_id),
            'batches_total': len(batch_states), 'batches_done': batch_states.count('done'),
            'batches_failed': batch_states.count('failed'),
        })
        obsolete = [old.id for old in ready if old.mode == microsoft.MODE]
    for old_id in obsolete:
        await _remove_microsoft(microsoft.directory(kb.tenant_id, kb.id, old_id))


async def _remove_microsoft(path) -> None:
    try:
        await asyncio.to_thread(microsoft.remove, path)
    except OSError:
        logger.warning('Microsoft GraphRAG snapshot cleanup failed', extra={'build_id': path.name})


async def _cleanup_terminal(factory, build_id: UUID) -> None:
    """Remove artifacts of a build that can never become visible."""
    with factory() as db:
        build = db.get(GraphBuildRecord, build_id)
        if build is None:
            return
        tenant_id, kb_id, mode, store = build.tenant_id, build.kb_id, build.mode, build.store
    if mode == microsoft.MODE:
        await _remove_microsoft(microsoft.directory(tenant_id, kb_id, build_id))
        return
    try:
        await _drop(factory, kb_id, build_id, store, tenant_id)
    except Exception:
        logger.warning('graph build artifact cleanup failed', extra={'build_id': str(build_id)}, exc_info=True)


async def cleanup_orphans(factory: sessionmaker[Session]) -> int:
    """Delete Microsoft snapshots that no pending, running or ready build can expose."""
    with factory() as db:
        keep = {str(build_id) for build_id in db.scalars(select(GraphBuildRecord.id).where(
            GraphBuildRecord.state.in_(('pending', 'running', 'ready'))))}
    return await asyncio.to_thread(microsoft.prune, microsoft.root(), keep)


async def _drop(factory, kb_id: UUID, build_id: UUID, store: str, tenant_id: UUID) -> None:
    graph_store = store_for(factory, store, tenant_id)
    try:
        await graph_store.delete(str(build_id))
    finally:
        await graph_store.close()
    with factory() as db:
        kb = db.get(KnowledgeBaseRecord, kb_id)
        index = stores.vector_index_for(db, kb) if kb else None
    if index is not None:
        try:
            await index.delete_versions(graph_collection(str(kb_id)), [str(build_id)])
        finally:
            await index.close()


def _rows(written: WrittenGraph, kb_id: str, build_id: str):
    """Index documents of a written graph: (id, text) with ``e:``, ``r:``, ``c:`` id prefixes."""
    names = {e.id: e.name for e in written.entities}
    for e in written.entities:
        yield f'e:{e.id}', f'{e.name} {e.type} {e.description}'
    for r in written.relations:
        yield f'r:{r.id}', f'{names.get(r.source_id, "")} {names.get(r.target_id, "")} {r.description} ' + ' '.join(r.keywords)
    for c in written.communities:
        yield f'c:{c.id}', f'{c.title} {c.summary}'


async def _index(factory, build_id: UUID, written: WrittenGraph) -> None:
    with factory() as db:
        build = db.get(GraphBuildRecord, build_id)
        kb = db.get(KnowledgeBaseRecord, build.kb_id)
        index = stores.vector_index_for(db, kb)
        use_vectors = bool(kb.indexing.get('vector')) and kb.embedding_model_id is not None
        ids = (kb.id, kb.tenant_id, kb.created_by, kb.embedding_model_id)
    kb_id, tenant_id, owner_id, model_id = ids
    docs = list(_rows(written, str(kb_id), str(build_id)))
    collection = graph_collection(str(kb_id))
    try:
        for start in range(0, len(docs), EMBED_BATCH):
            _ensure_running(factory, build_id)
            batch = docs[start:start + EMBED_BATCH]
            vectors: list = [None] * len(batch)
            dimension = None
            if use_vectors:
                client = embedding.embedder(factory, tenant_id, owner_id, model_id, 'knowledge.embedding')
                try:
                    vectors = await client.embed([text for _, text in batch])
                finally:
                    await client.close()
                dimension = len(vectors[0]) if vectors and vectors[0] else None
            await index.upsert(collection, [IndexRow(item_id, str(kb_id), str(build_id), tokenize(text), vector)
                                            for (item_id, text), vector in zip(batch, vectors)], dimension=dimension)
    finally:
        await index.close()

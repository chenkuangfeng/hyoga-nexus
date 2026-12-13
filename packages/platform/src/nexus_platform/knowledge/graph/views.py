"""Graph status and browsing for the management UI (openspec 2026-11-06-knowledge-base K2.6).

Everything here uses the same scope rules as search: elements whose source document versions are no longer
current and readable are not shown.
"""
from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from nexus_core.platform import utc_now
from nexus_knowledge.graph.retrieve import Limits
from nexus_platform.configuration import knowledge_settings
from nexus_platform.errors import Conflict
from nexus_platform.persistence.models import (GraphBuildRecord, GraphCommunityRecord, GraphEntityRecord,
                                               GraphRelationRecord, KnowledgeBaseRecord, KnowledgeChunkRecord,
                                               KnowledgeDocumentRecord, KnowledgeDocumentVersionRecord)
from nexus_platform.knowledge import access, search as base_search
from . import config as graph_config
from . import microsoft
from . import search as graph_search
from .build import schedule, store_for


def _build_view(build: GraphBuildRecord | None) -> dict[str, Any] | None:
    if build is None:
        return None
    return {'id': str(build.id), 'state': build.state, 'stage': build.stage, 'progress': build.progress,
            'mode': build.mode, 'entity_count': build.entity_count, 'relation_count': build.relation_count,
            'community_count': build.community_count, 'error': build.error, 'attempts': build.attempts,
            'created_at': build.created_at.isoformat(), 'updated_at': build.updated_at.isoformat()}


def status(db: Session, kb: KnowledgeBaseRecord) -> dict[str, Any]:
    """Configuration, the visible (ready) build and the newest unfinished or failed build."""
    ready = graph_search.ready_build(db, kb.id)
    history = db.scalars(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb.id)
                         .order_by(GraphBuildRecord.created_at.desc()).limit(8)).all()
    latest = history[0] if history else None
    raw = dict((kb.settings or {}).get('graph') or {})
    deployment = knowledge_settings()
    missing = (ready is not None and ready.mode == microsoft.MODE and ready.entity_count > 0
               and not microsoft.has_artifacts(microsoft.directory(kb.tenant_id, kb.id, ready.id)))
    covered = set(ready.version_ids if ready is not None else ())
    current = db.execute(select(KnowledgeDocumentRecord.current_version_id,
                                KnowledgeDocumentRecord.latest_version_id).where(
        KnowledgeDocumentRecord.kb_id == kb.id, KnowledgeDocumentRecord.status == 'active'))
    # A new upload has no current version until parsing finishes; count its latest version so the UI can warn
    # as soon as the file is queued, instead of only after the old snapshot is already missing a ready document.
    unindexed = sum(1 for current_id, latest_id in current
                    if (version_id := current_id or latest_id) is not None and str(version_id) not in covered)
    return {'enabled': bool(kb.indexing.get('graph')),
            'config': {'mode': raw.get('mode', 'graphrag_light'), 'store': raw.get('store', 'builtin'),
                       'model_id': raw.get('model_id'), 'entity_types': raw.get('entity_types', []),
                       **({'cache_type': raw.get('cache_type') or 'json',
                           'language': deployment.graph_language,
                           'concurrent_requests': deployment.graph_concurrent_requests,
                           'batch_size': deployment.graph_batch_size,
                           'max_tokens': deployment.graph_max_tokens,
                           'reasoning_effort': deployment.graph_reasoning_effort}
                          if raw.get('mode') == microsoft.MODE else {}),
                       'relation_types': raw.get('relation_types', []), 'instructions': raw.get('instructions', '')},
            'ready': _build_view(None if missing else ready), 'latest': _build_view(latest if latest is not ready else None),
            'history': [_build_view(item) for item in history],
            'unindexed_documents': unindexed,
            **({'artifact_error': microsoft.MISSING_ARTIFACTS} if missing else {})}


def request_rebuild(db: Session, kb: KnowledgeBaseRecord, user_id: UUID) -> dict[str, Any]:
    if not kb.indexing.get('graph'):
        raise Conflict('Graph indexing is not enabled for this knowledge base')
    graph_config.parse(kb.settings)
    from datetime import timedelta
    from .build import cancel_running
    cancel_running(db, kb.id, message='用户请求重建，旧构建已取消')
    build = schedule(db, kb, user_id, delay=timedelta(0), message='用户请求重建，构建已立即排队')
    return _build_view(build) or {}


def cancel_failed(db: Session, kb: KnowledgeBaseRecord) -> None:
    for build in db.scalars(select(GraphBuildRecord).where(GraphBuildRecord.kb_id == kb.id,
                                                           GraphBuildRecord.state == 'failed')):
        build.state, build.updated_at = 'cancelled', utc_now()


def _document_map(db: Session, version_ids: set[str]) -> tuple[dict[str, dict[str, str]], list[UUID]]:
    """Readable build versions as ``version id -> document`` plus UUIDs for chunk queries."""
    parsed: list[UUID] = []
    for value in version_ids:
        try:
            parsed.append(UUID(value))
        except ValueError:
            continue
    if not parsed:
        return {}, []
    rows = db.execute(select(KnowledgeDocumentVersionRecord.id, KnowledgeDocumentRecord.id,
                             KnowledgeDocumentRecord.filename).join(
        KnowledgeDocumentRecord, KnowledgeDocumentRecord.id == KnowledgeDocumentVersionRecord.document_id).where(
        KnowledgeDocumentVersionRecord.id.in_(parsed))).all()
    return ({str(version_id): {'document_id': str(document_id), 'document_name': filename}
             for version_id, document_id, filename in rows}, parsed)


def _matches(query: str, *values: Any) -> bool:
    wanted = query.strip().casefold()
    return not wanted or any(wanted in str(value or '').casefold() for value in values)


def _visible_sources(row: Any, allowed: set[str]) -> list[dict[str, str]]:
    return [source for source in (row.sources or []) if str(source.get('version_id') or '') in allowed]


def _browse_builtin(db: Session, build: GraphBuildRecord, allowed: set[str], resource: str, query: str,
                    offset: int, limit: int, documents: dict[str, dict[str, str]]) -> dict[str, Any]:
    if resource == 'entities':
        rows = db.scalars(select(GraphEntityRecord).where(GraphEntityRecord.build_id == build.id)
                          .order_by(GraphEntityRecord.degree.desc(), GraphEntityRecord.name)).all()
        visible = [(row, _visible_sources(row, allowed)) for row in rows]
        visible = [(row, sources) for row, sources in visible
                   if sources and _matches(query, row.name, row.entity_type, row.description)]
        items = [{'id': str(row.id), 'name': row.name, 'type': row.entity_type, 'description': row.description,
                  'degree': row.degree, 'source_count': len(sources),
                  'source_version_ids': sorted({str(source.get('version_id')) for source in sources})}
                 for row, sources in visible[offset:offset + limit]]
        return {'items': items, 'total': len(visible)}

    if resource == 'relations':
        entities = {str(row.id): row for row in db.scalars(select(GraphEntityRecord).where(
            GraphEntityRecord.build_id == build.id))}
        rows = db.scalars(select(GraphRelationRecord).where(GraphRelationRecord.build_id == build.id)
                          .order_by(GraphRelationRecord.weight.desc(), GraphRelationRecord.id)).all()
        visible = []
        for row in rows:
            sources = _visible_sources(row, allowed)
            source, target = entities.get(str(row.source_id)), entities.get(str(row.target_id))
            if not sources or source is None or target is None:
                continue
            if _matches(query, source.name, target.name, row.description, ' '.join(row.keywords or [])):
                visible.append((row, sources, source, target))
        items = [{'id': str(row.id), 'source_id': str(row.source_id), 'source': source.name,
                  'target_id': str(row.target_id), 'target': target.name, 'description': row.description,
                  'keywords': list(row.keywords or []), 'weight': row.weight, 'source_count': len(sources)}
                 for row, sources, source, target in visible[offset:offset + limit]]
        return {'items': items, 'total': len(visible)}

    if resource == 'segments':
        version_ids = [UUID(value) for value in build.version_ids if value in allowed]
        if not version_ids:
            return {'items': [], 'total': 0}
        statement = select(KnowledgeChunkRecord, KnowledgeDocumentRecord).join(
            KnowledgeDocumentVersionRecord, KnowledgeDocumentVersionRecord.id == KnowledgeChunkRecord.version_id).join(
            KnowledgeDocumentRecord, KnowledgeDocumentRecord.id == KnowledgeDocumentVersionRecord.document_id).where(
            KnowledgeChunkRecord.version_id.in_(version_ids), KnowledgeChunkRecord.parent_id.is_(None))
        if query.strip():
            pattern = f'%{query.strip()}%'
            statement = statement.where(or_(KnowledgeChunkRecord.content.ilike(pattern),
                                             KnowledgeDocumentRecord.filename.ilike(pattern)))
        total = int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)
        rows = db.execute(statement.order_by(KnowledgeDocumentRecord.filename, KnowledgeChunkRecord.ordinal)
                          .offset(offset).limit(limit)).all()
        items = []
        for chunk, document in rows:
            info = documents.get(str(chunk.version_id), {})
            items.append({'id': str(chunk.id), 'document_id': info.get('document_id', str(document.id)),
                          'document_name': info.get('document_name', document.filename),
                          'version_id': str(chunk.version_id), 'ordinal': chunk.ordinal, 'page': chunk.page,
                          'section': list(chunk.section or []), 'content': chunk.content,
                          'char_start': chunk.char_start, 'char_end': chunk.char_end})
        return {'items': items, 'total': total}

    if resource == 'communities':
        rows = db.scalars(select(GraphCommunityRecord).where(GraphCommunityRecord.build_id == build.id)
                          .order_by(GraphCommunityRecord.level, GraphCommunityRecord.title)).all()
        visible = [(row, _visible_sources(row, allowed)) for row in rows]
        visible = [(row, sources) for row, sources in visible
                   if sources and _matches(query, row.title, row.summary)]
        items = [{'id': str(row.id), 'level': row.level, 'title': row.title, 'summary': row.summary,
                  'size': len(row.entity_ids or []), 'source_count': len(sources)}
                 for row, sources in visible[offset:offset + limit]]
        return {'items': items, 'total': len(visible)}

    raise ValueError('unsupported graph resource')


async def browse(db: Session, tenant_id: UUID, user_id: UUID, kb_id: UUID, *, resource: str, query: str = '',
                 offset: int = 0, limit: int = 50) -> dict[str, Any]:
    """Paginated ready-build elements for the graph browser."""
    if resource not in ('entities', 'relations', 'segments', 'communities'):
        raise ValueError('unsupported graph resource')
    kb = access.readable_base(db, kb_id, tenant_id, user_id)
    scoped, _ = base_search.resolve_scope(db, tenant_id, user_id, requested=[kb_id])
    item = next((candidate for candidate in scoped if candidate.kb.id == kb.id), None)
    build = graph_search.ready_build(db, kb.id)
    base = {'resource': resource, 'build': _build_view(build), 'offset': offset, 'limit': limit}
    if item is None or build is None:
        return {**base, 'items': [], 'total': 0, 'restricted': True}
    allowed = set(item.version_ids)
    build_versions = {str(value) for value in build.version_ids}
    documents, _ = _document_map(db, build_versions & allowed)
    if build.mode == microsoft.MODE:
        if not microsoft.authorized(build, allowed, kb):
            return {**base, 'items': [], 'total': 0, 'restricted': True}
        if not microsoft.has_artifacts(microsoft.directory(kb.tenant_id, kb.id, build.id)):
            raise Conflict(microsoft.MISSING_ARTIFACTS)
        result = await asyncio.to_thread(microsoft.browse_table, microsoft.directory(kb.tenant_id, kb.id, build.id),
                                         resource, query, offset, limit, documents)
        return {**base, **result, 'restricted': False}
    return {**base, **_browse_builtin(db, build, allowed, resource, query, offset, limit, documents),
            'restricted': False}


async def overview(factory: sessionmaker[Session], db: Session, tenant_id: UUID, user_id: UUID, kb_id: UUID,
                   *, names: list[str], hops: int, limit: int) -> dict[str, Any]:
    """Nodes and edges to draw: the named entities with their neighbourhood, or the best-connected ones."""
    kb = access.readable_base(db, kb_id, tenant_id, user_id)
    scoped, _ = base_search.resolve_scope(db, tenant_id, user_id, requested=[kb_id])
    item = next((s for s in scoped if s.kb.id == kb.id), None)
    build = graph_search.ready_build(db, kb.id)
    if item is None or build is None:
        return {'nodes': [], 'edges': [], 'truncated': False, 'build': _build_view(build)}
    allowed = set(item.version_ids)
    limits = Limits(hops=max(1, min(hops, 3)), max_entities=max(5, min(limit, 200)), max_relations=max(5, min(limit * 2, 400)))
    if build.mode == microsoft.MODE:
        found = graph_search.GraphResult(str(kb.id))
        if microsoft.authorized(build, allowed, kb) and build.entity_count:
            try:
                graph = await asyncio.to_thread(microsoft.browse, microsoft.directory(kb.tenant_id, kb.id, build.id),
                                                names, limits.hops, limits.max_entities)
            except FileNotFoundError:
                raise Conflict(microsoft.MISSING_ARTIFACTS) from None
            found.entities, found.relations, found.communities = graph.entities, graph.relations, graph.communities
            if not names:
                found.truncated = build.entity_count > len(graph.entities) or build.relation_count > len(graph.relations)
    elif names:
        found = await graph_search.lookup_entities(factory, db, kb, build, allowed, names, limits)
    else:
        top = db.scalars(select(GraphEntityRecord).where(GraphEntityRecord.build_id == build.id)
                         .order_by(GraphEntityRecord.degree.desc(), GraphEntityRecord.id).limit(limits.max_entities)).all()
        seeds = [str(e.id) for e in top]
        found = graph_search.GraphResult(str(kb.id))
        graph_store = store_for(factory, build.store, kb.tenant_id)
        try:
            found = await graph_search._expand(graph_store, str(build.id), found, seeds, [], allowed,
                                               Limits(hops=1, max_entities=limits.max_entities,
                                                      max_relations=limits.max_relations))
        finally:
            await graph_store.close()
    return {'nodes': [{'id': e.id, 'name': e.name, 'type': e.type, 'description': e.description, 'degree': e.degree}
                      for e in found.entities],
            'edges': [{'id': r.id, 'source': r.source_id, 'target': r.target_id, 'description': r.description,
                       'keywords': list(r.keywords), 'weight': r.weight} for r in found.relations],
            'communities': [{'id': c.id, 'level': c.level, 'title': c.title, 'summary': c.summary,
                             'size': len(c.entity_ids)} for c in found.communities],
            'truncated': found.truncated, 'build': _build_view(build)}

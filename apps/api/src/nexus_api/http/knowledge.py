"""Knowledge base HTTP API (openspec 2026-11-06-knowledge-base K0–K1).

All routes live under ``/api/v1/tenants/{tenant_id}/knowledge`` and act from the caller's current space
``tenant_id``: bases of the space plus bases shared into it are readable; only bases of the space can be
changed. Workspace base creation is forbidden; enterprise creation uses the admin API. Every search
goes through the same Pre-Filter as the agent tools (``nexus_platform.knowledge.search``).

Choosing a feature the capability catalog marks ``planned`` answers 422 ``capability_planned``.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any, Literal
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from nexus_api.dependencies.platform import get_database_session, get_principal, get_tenant_header
from nexus_core.platform import Principal
from nexus_knowledge import capabilities
from nexus_knowledge import index as _engines  # noqa: F401  (registers the vector engines in the catalog)
from nexus_knowledge.ingest import anydoc
from nexus_knowledge import images as image_registry
from nexus_knowledge.ingest.parse import SUPPORTED_SUFFIXES, suffix_of
from nexus_platform.configuration import knowledge_settings
from nexus_platform.errors import Conflict, Forbidden, InvalidConfiguration, NotFound
from nexus_platform.identity.service import require_membership, resolve_user
from nexus_platform.knowledge import (access, chunks as chunk_service, faq as faq_service, organize,
                                      search as knowledge_search, service, stores)
from nexus_platform.persistence.models import (AuditRecord, KnowledgeBaseRecord, KnowledgeDocumentRecord,
                                               KnowledgeDocumentVersionRecord, KnowledgeChunkRecord, TenantRecord)
from nexus_platform.shared_spaces import kb_shares
from nexus_platform.tenants.service import ADMIN_ROLES

router = APIRouter(prefix='/api/v1/tenants/{tenant_id}/knowledge', tags=['Knowledge'])
# WeKnora mounts the image registry at the API root: neither a schema nor a
# pipeline id belongs to one knowledge base, so these routes carry no tenant
# prefix. They only need an authenticated caller.
global_router = APIRouter(prefix='/api/v1', tags=['Knowledge'])
logger = logging.getLogger(__name__)

_batch_download_active = 0
_batch_download_lock = asyncio.Lock()
_batch_download_slots = threading.BoundedSemaphore(4)

for _feature in ('retrieval_test', 'share', 'activity'):
    capabilities.mark_available('kb_feature', _feature)


def _user(db: Session, principal: Principal, tenant_id: UUID):
    user = resolve_user(db, principal)
    require_membership(db, tenant_id, user.id)
    return user


@router.get('/capabilities')
def list_capabilities(tenant_id: UUID, principal: Principal = Depends(get_principal),
                      db: Session = Depends(get_database_session)) -> dict[str, object]:
    """Every knowledge feature with ``status`` (available | planned), ``stage`` and ``verified``."""
    _user(db, principal, tenant_id)
    return {'groups': list(capabilities.GROUPS), 'items': capabilities.snapshot()}


# ---------------------------------------------------------------- knowledge bases

class ChunkingInput(BaseModel):
    chunk_size: int = Field(800, ge=100, le=10000)
    chunk_overlap: int = Field(120, ge=0, le=5000)


class BaseInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field('', max_length=2000)
    type: Literal['document', 'faq', 'wiki'] = 'document'
    indexing_strategy: dict[str, bool] = Field(default_factory=lambda: dict(service.DEFAULT_INDEXING))
    vector_store_id: str | None = None
    storage_backend_id: str | None = None
    embedding_model_id: UUID | None = None
    chunking_config: ChunkingInput = Field(default_factory=ChunkingInput)
    #: WeKnora configuration blocks of later stages, kept as submitted (FAQ, Wiki, graph, parser rules...).
    settings: dict[str, Any] = Field(default_factory=dict)
    #: ``private`` or ``tenant``; omitted means private for personal bases, tenant for enterprise bases.
    visibility: Literal['private', 'tenant', 'scoped'] | None = None


class BaseUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=160)
    description: str | None = Field(None, max_length=2000)
    indexing_strategy: dict[str, bool] | None = None
    embedding_model_id: UUID | None = None
    chunking_config: ChunkingInput | None = None
    visibility: Literal['private', 'tenant', 'scoped'] | None = None
    settings: dict[str, Any] | None = None


@router.get('/bases')
def list_bases(tenant_id: UUID, principal: Principal = Depends(get_principal),
               db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    rows = service.list_bases(db, tenant_id, user.id)
    return {'items': [service.base_view(db, kb, tenant_id, user.id) for kb in rows]}


# The admin app uses a distinct API namespace while the workspace keeps its
# domain route. Both are the same membership-filtered read operation.
admin_router = APIRouter(prefix='/api/v1/tenants/{tenant_id}/admin/knowledge', tags=['Knowledge administration'])
admin_router.add_api_route('/bases', list_bases, methods=['GET'], name='admin_list_knowledge_bases')


@router.post('/bases', status_code=201)
def create_base(tenant_id: UUID, body: BaseInput, principal: Principal = Depends(get_principal),
                db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """员工工作台仅维护已有库；企业建库使用具有独立权限校验的 admin 入口。"""
    _user(db, principal, tenant_id)
    raise Forbidden('Create knowledge bases in enterprise administration')


@router.get('/bases/{kb_id}')
def get_base(tenant_id: UUID, kb_id: UUID, principal: Principal = Depends(get_principal),
             db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    return service.base_view(db, access.readable_base(db, kb_id, tenant_id, user.id), tenant_id, user.id)


@router.patch('/bases/{kb_id}')
def update_base(tenant_id: UUID, kb_id: UUID, body: BaseUpdate, principal: Principal = Depends(get_principal),
                db: Session = Depends(get_database_session)) -> dict[str, Any]:
    changes = body.model_dump(exclude_unset=True)
    if 'chunking_config' in changes and changes['chunking_config'] is not None:
        changes['chunking_config'] = dict(changes['chunking_config'])
    with db.begin():
        user = _user(db, principal, tenant_id)
        kb = service.update_base(db, tenant_id, user.id, kb_id, changes)
    return service.base_view(db, kb, tenant_id, user.id)


@router.delete('/bases/{kb_id}', status_code=204)
def delete_base(tenant_id: UUID, kb_id: UUID, principal: Principal = Depends(get_principal),
                db: Session = Depends(get_database_session)) -> Response:
    with db.begin():
        user = _user(db, principal, tenant_id)
        service.delete_base(db, tenant_id, user.id, kb_id)
    return Response(status_code=204)


@router.post('/bases/{kb_id}/duplicate', status_code=201)
@admin_router.post('/bases/{kb_id}/duplicate', status_code=201)
def duplicate_base(tenant_id: UUID, kb_id: UUID, principal: Principal = Depends(get_principal),
                   db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Copy settings only (documents, chunks, shares and pin state are not copied)."""
    with db.begin():
        user = _user(db, principal, tenant_id)
        kb = service.duplicate_base(db, tenant_id, user.id, kb_id)
    return service.base_view(db, kb, tenant_id, user.id)


@router.post('/bases/{kb_id}/profile/generate', status_code=202)
def generate_profile(tenant_id: UUID, kb_id: UUID, principal: Principal = Depends(get_principal),
                     db: Session = Depends(get_database_session)) -> dict[str, bool]:
    """Queue regeneration of the base's profile (a short description built from its documents)."""
    from nexus_platform.knowledge import enrich
    with db.begin():
        user = _user(db, principal, tenant_id)
        kb = access.maintainable_base(db, kb_id, tenant_id, user.id)
        enrich.request_profile(db, kb)
    return {'queued': True}


@router.post('/bases/{kb_id}/rebuild')
def rebuild_base(tenant_id: UUID, kb_id: UUID, principal: Principal = Depends(get_principal),
                 db: Session = Depends(get_database_session)) -> dict[str, int]:
    with db.begin():
        user = _user(db, principal, tenant_id)
        count = service.rebuild_base(db, tenant_id, user.id, kb_id)
    return {'documents': count}


# ---------------------------------------------------------------- graph

class GraphStoreInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    engine: str = Field(min_length=1, max_length=32)
    connection_config: dict[str, Any] = Field(default_factory=dict)


@router.get('/graph-stores')
def list_graph_stores(tenant_id: UUID, principal: Principal = Depends(get_principal),
                      db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """``items``: stores a base can use (builtin + registered); ``engines``: catalog of graph store engines."""
    user = _user(db, principal, tenant_id)
    return {'items': stores.list_graph_stores(db, tenant_id, user.id),
            'engines': [{'engine': row['key'], 'name': row['label'], 'status': row['status'], 'stage': row['stage'],
                         'verified': row['verified'], 'builtin': row['key'] == 'builtin'}
                        for row in capabilities.snapshot() if row['group'] == 'graph_store']}


@router.post('/graph-stores', status_code=201)
def create_graph_store(tenant_id: UUID, body: GraphStoreInput, principal: Principal = Depends(get_principal),
                       db: Session = Depends(get_database_session)) -> dict[str, Any]:
    with db.begin():
        user = _user(db, principal, tenant_id)
        row = stores.create_graph_store(db, tenant_id, user.id, name=body.name, engine=body.engine,
                                        connection_config=body.connection_config)
    return stores.graph_store_view(row)


@router.delete('/graph-stores/{store_id}', status_code=204)
def delete_graph_store(tenant_id: UUID, store_id: UUID, principal: Principal = Depends(get_principal),
                       db: Session = Depends(get_database_session)) -> Response:
    with db.begin():
        user = _user(db, principal, tenant_id)
        stores.delete_graph_store(db, tenant_id, user.id, store_id)
    return Response(status_code=204)


@router.post('/graph-stores/test')
async def test_graph_store_draft(tenant_id: UUID, body: GraphStoreInput, principal: Principal = Depends(get_principal),
                                 db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Connection test of an unsaved graph store configuration (space admins)."""
    from nexus_platform.tenants.service import ADMIN_ROLES
    user = resolve_user(db, principal)
    require_membership(db, tenant_id, user.id, roles=ADMIN_ROLES)
    capabilities.require_available('graph_store', body.engine)
    from nexus_platform.knowledge.connections import check_store
    check_store('graph', body.engine, body.connection_config)
    return await _ping_graph_store(body.engine, body.connection_config)


@router.post('/graph-stores/{store_id}/test')
async def test_graph_store(tenant_id: UUID, store_id: str, principal: Principal = Depends(get_principal),
                           db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    if store_id == stores.BUILTIN:
        return {'ok': True, 'details': {'engine': 'builtin'}}
    from nexus_platform.persistence.models import GraphStoreRecord
    row = db.get(GraphStoreRecord, UUID(store_id))
    if row is None or row.tenant_id != tenant_id:
        raise NotFound('Graph store not found')
    return await _ping_graph_store(row.engine, stores.reveal_config(row.id, row.connection_config))


async def _ping_graph_store(engine: str, config: dict[str, Any]) -> dict[str, Any]:
    if engine != 'neo4j':
        return {'ok': False, 'code': 'unsupported', 'message': engine}
    from nexus_platform.knowledge.graph.neo4j import Neo4jError, Neo4jGraphStore
    try:
        store = Neo4jGraphStore(config)
        try:
            return {'ok': True, 'details': await store.ping()}
        finally:
            await store.close()
    except Neo4jError as exc:
        return {'ok': False, 'code': exc.code, 'message': str(exc)[:300]}


@router.get('/bases/{kb_id}/graph')
def get_graph_status(tenant_id: UUID, kb_id: UUID, principal: Principal = Depends(get_principal),
                     db: Session = Depends(get_database_session)) -> dict[str, Any]:
    from nexus_platform.knowledge.graph import views
    user = _user(db, principal, tenant_id)
    return views.status(db, access.readable_base(db, kb_id, tenant_id, user.id))


@router.post('/bases/{kb_id}/graph/rebuild', status_code=202)
def rebuild_graph(tenant_id: UUID, kb_id: UUID, principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_database_session)) -> dict[str, Any]:
    from nexus_platform.knowledge.graph import views
    with db.begin():
        user = _user(db, principal, tenant_id)
        kb = access.maintainable_base(db, kb_id, tenant_id, user.id)
        build = views.request_rebuild(db, kb, user.id)
    return build


@router.get('/bases/{kb_id}/graph/overview')
async def graph_overview(tenant_id: UUID, kb_id: UUID, request: Request, names: str = Query('', max_length=500),
                         hops: int = Query(1, ge=1, le=3), limit: int = Query(60, ge=5, le=200),
                         principal: Principal = Depends(get_principal),
                         db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Nodes and edges for the graph browser: entities named in ``names`` (comma separated) with neighbours."""
    from nexus_platform.knowledge.graph import views
    user = _user(db, principal, tenant_id)
    factory = getattr(request.app.state, 'session_factory', None) or sessionmaker(
        bind=db.get_bind(), expire_on_commit=False, autoflush=False)
    wanted = [name.strip() for name in names.split(',') if name.strip()][:10]
    return await views.overview(factory, db, tenant_id, user.id, kb_id, names=wanted, hops=hops, limit=limit)


@router.get('/bases/{kb_id}/graph/browse')
async def graph_browse(tenant_id: UUID, kb_id: UUID,
                       resource: Literal['entities', 'relations', 'segments', 'communities'] = 'entities',
                       q: str = Query('', max_length=200), offset: int = Query(0, ge=0),
                       limit: int = Query(50, ge=1, le=100), principal: Principal = Depends(get_principal),
                       db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Paginated entities, relations, source segments and communities of the visible ready graph build."""
    from nexus_platform.knowledge.graph import views
    user = _user(db, principal, tenant_id)
    return await views.browse(db, tenant_id, user.id, kb_id, resource=resource, query=q, offset=offset, limit=limit)


# ---------------------------------------------------------------- documents

def _filter_time(raw: str | None, field: str) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip().replace('Z', '+00:00'))
    except ValueError:
        raise ValueError(f'invalid {field}') from None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


@router.get('/bases/{kb_id}/documents')
@admin_router.get('/bases/{kb_id}/documents')
def list_documents(tenant_id: UUID, kb_id: UUID, keyword: str = Query('', max_length=200),
                   tag_ids: str = Query('', max_length=2000), folder_path: str | None = Query(None, max_length=1024),
                   folder_recursive: bool = False, file_type: str = Query('', max_length=16),
                   parse_status: str = Query('', max_length=16), source: str = Query('', max_length=64),
                   start_time: str | None = Query(None, max_length=64), end_time: str | None = Query(None, max_length=64),
                   sort_by: Literal['created_at', 'updated_at', 'file_name'] = 'created_at',
                   sort_order: Literal['asc', 'desc'] = 'desc',
                   offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
                   principal: Principal = Depends(get_principal),
                   db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    rows, total = service.list_documents(
        db, tenant_id, user.id, kb_id, keyword=keyword, offset=offset, limit=limit,
        tag_ids=[t for t in tag_ids.split(',') if t], folder=folder_path, recursive=folder_recursive,
        file_type=file_type, parse_status=parse_status, source=source,
        start_time=_filter_time(start_time, 'start_time'), end_time=_filter_time(end_time, 'end_time'),
        sort_by=sort_by, sort_order=sort_order)
    return {'items': [service.document_view(db, doc) for doc in rows], 'total': total}


@router.delete('/bases/{kb_id}/knowledge')
@router.delete('/bases/{kb_id}/documents')
def clear_knowledge_base(tenant_id: UUID, kb_id: UUID, principal: Principal = Depends(get_principal),
                         db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """WeKnora clear-contents: owner/manager removes every document, the base stays."""
    with db.begin():
        user = _user(db, principal, tenant_id)
        deleted = service.clear_base_documents(db, tenant_id, user.id, kb_id)
    if deleted == 0:
        return {'success': True, 'message': 'Knowledge base is already empty',
                'data': {'deleted_count': 0}}
    return {'success': True, 'message': 'Knowledge base contents clear task submitted',
            'data': {'deleted_count': deleted}}


@router.post('/bases/{kb_id}/documents', status_code=201)
@admin_router.post('/bases/{kb_id}/documents', status_code=201)
async def upload_document(tenant_id: UUID, kb_id: UUID, file: UploadFile = File(...),
                          filename: str | None = Form(None), folder_path: str | None = Form(None, max_length=1024),
                          principal: Principal = Depends(get_principal),
                          db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Upload into a directory, accepting the legacy path-qualified filename."""
    limit = knowledge_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    name = (filename or file.filename or '').replace('\\', '/')
    relative, _, name = name.rpartition('/')
    folder = organize.clean_folder(relative if folder_path is None and filename else folder_path)
    user_id = _user(db, principal, tenant_id).id
    kb, digest, duplicate = service.prepare_upload(db, tenant_id, user_id, kb_id, name, data, limit, folder=folder)
    if duplicate is not None:
        return {'document': service.document_view(db, duplicate), 'deduplicated': True}
    existing = db.scalar(select(KnowledgeDocumentRecord.id).where(
        KnowledgeDocumentRecord.kb_id == kb.id, KnowledgeDocumentRecord.status == 'active',
        KnowledgeDocumentRecord.folder_path == folder, KnowledgeDocumentRecord.filename == name.strip()))
    document_id, version_id = existing or uuid4(), uuid4()
    blob = stores.blob_store_for(db, kb)
    key = service.blob_key(kb, document_id, version_id)
    db.rollback()  # end the read transaction before the (possibly slow) file write; do not touch kb after this
    await blob.put(key, data)
    with db.begin():
        kb = access.lock_maintainable_base(db, kb_id, tenant_id, user_id)
        duplicate = service.find_upload_duplicate(db, kb.id, folder, digest)
        doc = duplicate
        if doc is None:
            doc, _ = service.add_version(db, kb, user_id, name, digest, len(data), document_id, version_id, folder=folder)
        result = {'document': service.document_view(db, doc), 'deduplicated': duplicate is not None}
    if duplicate is not None:
        try:
            await blob.delete(key)
        except Exception:
            logger.warning('Could not remove a redundant knowledge upload')
    return result


class ManualKnowledgeInput(BaseModel):
    title: str = Field('', max_length=255)
    content: str
    status: str = 'draft'
    tag_ids: list[str] = Field(default_factory=list)
    channel: str = 'web'
    process_config: dict[str, Any] | None = None


@router.post('/bases/{kb_id}/manual', status_code=201)
async def create_manual_document(tenant_id: UUID, kb_id: UUID, body: ManualKnowledgeInput,
                                 principal: Principal = Depends(get_principal),
                                 db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Create Markdown knowledge; ``draft`` is stored without indexing and ``publish`` queues ingestion."""
    if len(body.content) > service.MANUAL_MAX_RUNES:
        raise ValueError(f'content exceeds {service.MANUAL_MAX_RUNES} characters')
    if not body.content.strip():
        raise ValueError('content cannot be empty')
    if body.status.strip().lower() not in ('draft', 'publish'):
        raise ValueError('status must be draft or publish')
    user_id = _user(db, principal, tenant_id).id
    kb = access.maintainable_base(db, kb_id, tenant_id, user_id)
    doc_id, version_id = uuid4(), uuid4()
    blob = stores.blob_store_for(db, kb)
    key = service.blob_key(kb, doc_id, version_id)
    db.rollback()
    await blob.put(key, body.content.encode('utf-8'))
    try:
        with db.begin():
            doc, _ = service.save_manual(db, tenant_id, user_id, kb_id, document_id=doc_id,
                                         version_id=version_id, title=body.title, content=body.content,
                                         status=body.status, tag_ids=body.tag_ids)
    except Exception:
        try:
            await blob.delete(key)
        except Exception:
            logger.warning('Could not remove a failed manual upload')
        raise
    return service.document_view(db, doc)


@router.put('/manual/{document_id}')
async def update_manual_document(tenant_id: UUID, document_id: UUID, body: ManualKnowledgeInput,
                                 principal: Principal = Depends(get_principal),
                                 db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Edit only a manual Markdown document; uploaded files keep their original bytes."""
    if len(body.content) > service.MANUAL_MAX_RUNES:
        raise ValueError(f'content exceeds {service.MANUAL_MAX_RUNES} characters')
    if not body.content.strip():
        raise ValueError('content cannot be empty')
    if body.status.strip().lower() not in ('draft', 'publish'):
        raise ValueError('status must be draft or publish')
    user_id = _user(db, principal, tenant_id).id
    kb, doc = service.readable_document(db, tenant_id, user_id, document_id)
    kb = access.maintainable_base(db, kb.id, tenant_id, user_id)
    if doc.source_type != 'manual':
        raise Conflict('Only manual knowledge can be edited online')
    version_id = uuid4()
    title = body.title.strip() or doc.filename.rsplit('.', 1)[0]
    blob = stores.blob_store_for(db, kb)
    key = service.blob_key(kb, doc.id, version_id)
    db.rollback()
    await blob.put(key, body.content.encode('utf-8'))
    with db.begin():
        doc, _ = service.save_manual(db, tenant_id, user_id, kb.id, document_id=doc.id,
                                     version_id=version_id, title=title, content=body.content,
                                     status=body.status, tag_ids=body.tag_ids)
    return service.document_view(db, doc)


class UrlKnowledgeInput(BaseModel):
    url: str
    file_name: str = ''
    file_type: str = ''
    enable_multimodel: bool | None = None
    title: str = ''
    tag_ids: list[str] = Field(default_factory=list)
    channel: str = 'web'
    process_config: dict[str, Any] | None = None


def _url_filename(url: str, requested: str, content_type: str, title: str) -> str:
    name = (requested or '').strip().replace('\\', '/').rsplit('/', 1)[-1]
    if not name:
        name = unquote(urlsplit(url).path.rsplit('/', 1)[-1])
    known = SUPPORTED_SUFFIXES | {f'.{ext}' for ext in anydoc.EXTRA}
    if suffix_of(name) in known:
        return name
    base = (title or name or 'webpage').strip().replace('\\', '/').rsplit('/', 1)[-1] or 'webpage'
    if base.lower().endswith(tuple(known)):
        return base
    media_type = content_type.split(';', 1)[0].strip().lower()
    extension = {'.pdf': '.pdf'}.get(media_type)
    if media_type == 'application/pdf':
        extension = '.pdf'
    elif media_type in ('text/plain', 'text/markdown'):
        extension = '.md' if media_type == 'text/markdown' else '.txt'
    else:
        extension = '.html'
    return base if suffix_of(base) == extension else f'{base}{extension}'


@router.post('/bases/{kb_id}/url', status_code=201)
async def create_document_from_url(tenant_id: UUID, kb_id: UUID, body: UrlKnowledgeInput,
                                   principal: Principal = Depends(get_principal),
                                   db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Fetch a public URL (SSRF-checked) and ingest it as a file or web page."""
    user_id = _user(db, principal, tenant_id).id
    kb = access.maintainable_base(db, kb_id, tenant_id, user_id)
    parsed = urlsplit(body.url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('url must be an absolute http(s) URL')
    from nexus_platform.knowledge.connections import check_host

    try:
        check_host(parsed.hostname)
    except InvalidConfiguration as exc:
        raise ValueError(str(exc)) from None
    duplicate = next((doc for doc in db.scalars(select(KnowledgeDocumentRecord).where(
        KnowledgeDocumentRecord.kb_id == kb.id, KnowledgeDocumentRecord.status == 'active',
        KnowledgeDocumentRecord.source_type == 'url'))
        if str((doc.custom_metadata or {}).get('source_url') or '') == body.url), None)
    if duplicate is not None:
        raise Conflict('This URL has already been imported')
    limit = knowledge_settings().max_upload_mb * 1024 * 1024
    try:
        async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=30.0) as client:
            async with client.stream('GET', body.url) as response:
                if 300 <= response.status_code < 400:
                    raise ValueError('redirecting URLs are not accepted; use the final URL')
                if response.status_code >= 400:
                    raise ValueError(f'URL returned HTTP {response.status_code}')
                chunks, size = [], 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > limit:
                        raise ValueError(f'URL exceeds the {limit // (1024 * 1024)} MB upload limit')
                    chunks.append(chunk)
                data = b''.join(chunks)
                content_type = response.headers.get('content-type', '')
    except httpx.HTTPError as exc:
        raise ValueError(f'Could not fetch URL: {type(exc).__name__}') from None
    if not data:
        raise ValueError('URL returned an empty body')
    filename = _url_filename(body.url, body.file_name, content_type, body.title)
    clash = db.scalar(select(KnowledgeDocumentRecord.id).where(
        KnowledgeDocumentRecord.kb_id == kb.id, KnowledgeDocumentRecord.status == 'active',
        KnowledgeDocumentRecord.filename == filename))
    if clash is not None:
        raise Conflict('A document with this file name already exists')
    doc_id, version_id = uuid4(), uuid4()
    blob = stores.blob_store_for(db, kb)
    key = service.blob_key(kb, doc_id, version_id)
    db.rollback()
    await blob.put(key, data)
    try:
        with db.begin():
            kb = access.lock_maintainable_base(db, kb_id, tenant_id, user_id)
            doc, _ = service.add_version(db, kb, user_id, filename, service.hashlib.sha256(data).hexdigest(),
                                         len(data), doc_id, version_id, source_type='url')
            known = {str(t) for t in db.scalars(select(__import__('nexus_platform.persistence.models', fromlist=['KnowledgeTagRecord']).KnowledgeTagRecord.id).where(
                __import__('nexus_platform.persistence.models', fromlist=['KnowledgeTagRecord']).KnowledgeTagRecord.kb_id == kb.id))}
            if any(str(t) not in known for t in body.tag_ids):
                raise NotFound('Tag not found')
            doc.tag_ids = list(dict.fromkeys(str(t) for t in body.tag_ids))
            doc.custom_metadata = {**doc.custom_metadata, 'source_url': body.url}
            doc.updated_at = service.utc_now()
    except Exception:
        try:
            await blob.delete(key)
        except Exception:
            logger.warning('Could not remove a failed URL upload')
        raise
    return service.document_view(db, doc)


@router.get('/documents/{document_id}')
def get_document(tenant_id: UUID, document_id: UUID, principal: Principal = Depends(get_principal),
                 db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    _, doc = service.readable_document(db, tenant_id, user.id, document_id)
    return service.document_view(db, doc)


class DocumentUpdateInput(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = None
    custom_metadata: dict[str, Any] | None = None


@router.put('/documents/{document_id}')
def update_document(tenant_id: UUID, document_id: UUID, body: DocumentUpdateInput,
                    principal: Principal = Depends(get_principal),
                    db: Session = Depends(get_database_session)) -> dict[str, Any]:
    with db.begin():
        user = _user(db, principal, tenant_id)
        changes = body.model_dump(exclude_unset=True)
        doc = service.update_document(db, tenant_id, user.id, document_id, changes)
    return service.document_view(db, doc)


@router.post('/documents/{document_id}/regenerate-summary')
def regenerate_document_summary(tenant_id: UUID, document_id: UUID,
                                principal: Principal = Depends(get_principal),
                                db: Session = Depends(get_database_session)) -> dict[str, Any]:
    with db.begin():
        user = _user(db, principal, tenant_id)
        doc = service.regenerate_summary(db, tenant_id, user.id, document_id)
    return service.document_view(db, doc)


@router.post('/documents/{document_id}/cancel-parse')
def cancel_document_parse(tenant_id: UUID, document_id: UUID, principal: Principal = Depends(get_principal),
                          db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Cancel pending/parsing work; repeated cancellation is idempotent like WeKnora."""
    with db.begin():
        user = _user(db, principal, tenant_id)
        service.cancel_parse(db, tenant_id, user.id, document_id)
        doc = db.get(KnowledgeDocumentRecord, document_id)
    return service.document_view(db, doc)


@router.get('/documents/{document_id}/spans')
@router.get('/documents/{document_id}/stages')
def get_document_spans(tenant_id: UUID, document_id: UUID, attempt: int | None = Query(None, ge=1),
                       principal: Principal = Depends(get_principal),
                       db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """WeKnora five-stage processing trace; Nexus synthesizes it from the document version state."""
    user = _user(db, principal, tenant_id)
    return service.document_spans(db, tenant_id, user.id, document_id, attempt=attempt)


@router.get('/documents/{document_id}/versions')
def list_versions(tenant_id: UUID, document_id: UUID, principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    return {'items': [service.version_view(v) for v in service.list_versions(db, tenant_id, user.id, document_id)]}


@router.get('/documents/{document_id}/chunks')
def list_chunks(tenant_id: UUID, document_id: UUID, offset: int = Query(0, ge=0),
                limit: int = Query(50, ge=1, le=200), page: int | None = Query(None, ge=1),
                page_size: int | None = Query(None, ge=1, le=100),
                chunk_type: list[str] = Query([]),
                principal: Principal = Depends(get_principal),
                db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """WeKnora chunk list: ``page/page_size/chunk_type``; legacy ``offset/limit`` still works."""
    user = _user(db, principal, tenant_id)
    size = page_size or limit
    start = (page - 1) * size if page is not None else offset
    rows, total = chunk_service.list_chunks(
        db, tenant_id, user.id, document_id, chunk_types=chunk_type or ('text',), offset=start, limit=size)
    return {'items': [chunk_service.chunk_view(chunk, document_id) for chunk in rows], 'total': total,
            'page': page or (start // size + 1), 'page_size': size}


class ChunkUpdateInput(BaseModel):
    content: str | None = None
    is_enabled: bool | None = None
    expected_revision: int | None = Field(None, ge=0)


class ChunkRevertInput(BaseModel):
    revision: int = Field(ge=0)
    expected_revision: int | None = Field(None, ge=0)


class GeneratedQuestionInput(BaseModel):
    question_id: str | None = Field(None, max_length=160)
    question: str = Field(min_length=1, max_length=4000)


class GeneratedQuestionDeleteInput(BaseModel):
    question_id: str = Field(min_length=1, max_length=160)


@router.get('/chunks/by-id/{chunk_id}')
def get_chunk_by_id(tenant_id: UUID, chunk_id: UUID, principal: Principal = Depends(get_principal),
                    db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    chunk, doc = chunk_service.get_chunk(db, tenant_id, user.id, chunk_id)
    return chunk_service.chunk_view(chunk, doc.id)


@router.delete('/chunks/{document_id}/{chunk_id}')
@router.delete('/documents/{document_id}/chunks/{chunk_id}')
async def delete_chunk(tenant_id: UUID, document_id: UUID, chunk_id: UUID,
                       principal: Principal = Depends(get_principal),
                       db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Delete one chunk; index rows and generated questions are removed after the row commits."""
    with db.begin():
        user = _user(db, principal, tenant_id)
        chunk, doc = chunk_service.get_chunk(db, tenant_id, user.id, chunk_id)
        if doc.id != document_id:
            raise NotFound('Chunk not found')
        kb, ids = chunk_service.delete_chunk(db, tenant_id, user.id, chunk_id)
    db.rollback()
    try:
        await chunk_service.delete_index_ids(db, kb, ids)
    except Exception:
        logger.exception('Knowledge chunk %s deleted but its index rows could not be removed', chunk_id)
    return {'success': True, 'deleted': True, 'message': 'Chunk deleted'}


@router.delete('/chunks/{document_id}')
@router.delete('/documents/{document_id}/chunks')
async def delete_document_chunks(tenant_id: UUID, document_id: UUID,
                                 principal: Principal = Depends(get_principal),
                                 db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """WeKnora ``DELETE /chunks/{knowledge_id}``: delete every chunk of the document."""
    with db.begin():
        user = _user(db, principal, tenant_id)
        kb, ids, deleted = chunk_service.delete_document_chunks(db, tenant_id, user.id, document_id)
    db.rollback()
    try:
        await chunk_service.delete_index_ids(db, kb, ids)
    except Exception:
        logger.exception('Document %s chunks deleted but index rows could not be removed', document_id)
    return {'success': True, 'deleted': deleted, 'message': 'All chunks under knowledge deleted'}


# ---------------------------------------------------------------- WeKnora batch knowledge operations

class KnowledgeBatchInput(BaseModel):
    """Body of batch-delete / batch-reparse: one knowledge base, up to 200 deduplicated ids."""

    kb_id: UUID
    ids: list[UUID] = Field(default_factory=list, max_length=200)
    knowledge_ids: list[UUID] | None = Field(default=None, max_length=200)
    process_config: dict[str, Any] | None = None

    def selected(self) -> list[UUID]:
        return list(self.ids or self.knowledge_ids or [])


class MoveToFolderInput(BaseModel):
    kb_id: UUID
    knowledge_ids: list[UUID] = Field(default_factory=list, max_length=200)
    ids: list[UUID] | None = Field(default=None, max_length=200)
    folder_path: str = Field('', max_length=1024)

    def selected(self) -> list[UUID]:
        return list(self.knowledge_ids or self.ids or [])


@router.post('/batch-delete')
def batch_delete(tenant_id: UUID, body: KnowledgeBatchInput, principal: Principal = Depends(get_principal),
                 db: Session = Depends(get_database_session)) -> dict[str, Any]:
    with db.begin():
        user = _user(db, principal, tenant_id)
        task_id, deleted = service.batch_delete_documents(
            db, tenant_id, user.id, body.kb_id, body.selected())
    return {'success': True, 'message': 'Batch delete task submitted',
            'data': {'task_id': task_id, 'deleted_count': deleted}}


@router.post('/batch-reparse')
def batch_reparse(tenant_id: UUID, body: KnowledgeBatchInput, principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_database_session)) -> dict[str, Any]:
    with db.begin():
        user = _user(db, principal, tenant_id)
        task_id, count = service.batch_reparse_documents(
            db, tenant_id, user.id, body.kb_id, body.selected())
    return {'success': True, 'message': 'Batch reparse task submitted',
            'data': {'task_id': task_id, 'reparse_count': count}}


@router.post('/folder')
def move_to_folder(tenant_id: UUID, body: MoveToFolderInput, principal: Principal = Depends(get_principal),
                   db: Session = Depends(get_database_session)) -> dict[str, Any]:
    with db.begin():
        user = _user(db, principal, tenant_id)
        moved, folder = service.move_documents_to_folder(
            db, tenant_id, user.id, body.kb_id, body.selected(), body.folder_path)
    return {'success': True, 'data': {'moved_count': moved, 'folder_path': folder}}


@router.get('/batch')
def get_knowledge_batch(tenant_id: UUID, ids: list[str] = Query([]), kb_id: UUID | None = Query(None),
                        principal: Principal = Depends(get_principal),
                        db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """WeKnora ``GET /knowledge/batch``: details of several readable documents."""
    user = _user(db, principal, tenant_id)
    rows: list[dict[str, Any]] = []
    for raw in ids:
        try:
            document_id = UUID(raw)
        except ValueError:
            continue
        try:
            kb, doc = service.readable_document(db, tenant_id, user.id, document_id)
        except NotFound:
            continue
        if kb_id is not None and kb.id != kb_id:
            continue
        rows.append(service.document_view(db, doc))
    return {'success': True, 'data': rows, 'items': rows}


@router.put('/documents/{document_id}/chunks/{chunk_id}')
async def update_document_chunk(tenant_id: UUID, document_id: UUID, chunk_id: UUID, body: ChunkUpdateInput,
                                principal: Principal = Depends(get_principal),
                                db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Edit text/enabled state with an optional optimistic-lock revision, then re-index the chunk."""
    with db.begin():
        user = _user(db, principal, tenant_id)
        kb, doc, chunk, stale = chunk_service.update_chunk(
            db, tenant_id, user.id, chunk_id, content=body.content, is_enabled=body.is_enabled,
            expected_revision=body.expected_revision)
        if doc.id != document_id:
            raise NotFound('Chunk not found')
        kb_id, view = kb.id, chunk_service.chunk_view(chunk, doc.id)
    db.rollback()
    status, dimension = 'ready', None
    try:
        dimension = await chunk_service.sync_chunk_index(db, kb, chunk, stale)
    except Exception:
        logger.exception('Knowledge chunk %s saved but re-index failed', chunk_id)
        status = 'failed'
    db.rollback()
    with db.begin():
        current = db.get(KnowledgeChunkRecord, chunk_id)
        if current is not None:
            current.index_status = status
        base = db.get(KnowledgeBaseRecord, kb_id)
        if base is not None and dimension is not None and base.embedding_dimension is None:
            base.embedding_dimension = dimension
        doc = db.get(KnowledgeDocumentRecord, document_id)
        result = chunk_service.chunk_view(current, document_id) if current is not None else view
    document = service.document_view(db, doc)
    return {'chunk': result, 'summary_status': document['summary_status'],
            'description': document['description']}


@router.get('/documents/{document_id}/chunks/{chunk_id}/revisions')
def list_chunk_revisions(tenant_id: UUID, document_id: UUID, chunk_id: UUID,
                         principal: Principal = Depends(get_principal),
                         db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    chunk, doc = chunk_service.get_chunk(db, tenant_id, user.id, chunk_id)
    if doc.id != document_id:
        raise NotFound('Chunk not found')
    return {'items': [chunk_service.revision_view(row)
                      for row in chunk_service.list_chunk_revisions(db, tenant_id, user.id, chunk_id)]}


@router.post('/documents/{document_id}/chunks/{chunk_id}/revert')
async def revert_document_chunk(tenant_id: UUID, document_id: UUID, chunk_id: UUID, body: ChunkRevertInput,
                                principal: Principal = Depends(get_principal),
                                db: Session = Depends(get_database_session)) -> dict[str, Any]:
    with db.begin():
        user = _user(db, principal, tenant_id)
        kb, doc, chunk, stale = chunk_service.revert_chunk(
            db, tenant_id, user.id, chunk_id, body.revision, body.expected_revision)
        if doc.id != document_id:
            raise NotFound('Chunk not found')
        kb_id, view = kb.id, chunk_service.chunk_view(chunk, doc.id)
    db.rollback()
    status, dimension = 'ready', None
    try:
        dimension = await chunk_service.sync_chunk_index(db, kb, chunk, stale)
    except Exception:
        logger.exception('Knowledge chunk %s reverted but re-index failed', chunk_id)
        status = 'failed'
    db.rollback()
    with db.begin():
        current = db.get(KnowledgeChunkRecord, chunk_id)
        if current is not None:
            current.index_status = status
        base = db.get(KnowledgeBaseRecord, kb_id)
        if base is not None and dimension is not None and base.embedding_dimension is None:
            base.embedding_dimension = dimension
        doc = db.get(KnowledgeDocumentRecord, document_id)
        result = chunk_service.chunk_view(current, document_id) if current is not None else view
    document = service.document_view(db, doc)
    return {'chunk': result, 'summary_status': document['summary_status'],
            'description': document['description']}


@router.put('/chunks/by-id/{chunk_id}/questions')
async def upsert_generated_question(tenant_id: UUID, chunk_id: UUID, body: GeneratedQuestionInput,
                                    principal: Principal = Depends(get_principal),
                                    db: Session = Depends(get_database_session)) -> dict[str, Any]:
    with db.begin():
        user = _user(db, principal, tenant_id)
        kb, doc, chunk, question = chunk_service.upsert_question(
            db, tenant_id, user.id, chunk_id, body.question, body.question_id)
        kb_id = kb.id
    db.rollback()
    try:
        await chunk_service.sync_chunk_index(db, kb, chunk)
        status = 'ready'
    except Exception:
        logger.exception('Generated question saved but chunk %s re-index failed', chunk_id)
        status = 'failed'
    db.rollback()
    with db.begin():
        current = db.get(KnowledgeChunkRecord, chunk_id)
        if current is not None:
            current.index_status = status
    return {'item': question, 'index_status': status}


@router.delete('/chunks/by-id/{chunk_id}/questions')
async def delete_generated_question(tenant_id: UUID, chunk_id: UUID, body: GeneratedQuestionDeleteInput,
                                    principal: Principal = Depends(get_principal),
                                    db: Session = Depends(get_database_session)) -> dict[str, Any]:
    with db.begin():
        user = _user(db, principal, tenant_id)
        kb, chunk, source_id = chunk_service.delete_question(
            db, tenant_id, user.id, chunk_id, body.question_id)
    db.rollback()
    try:
        await chunk_service.delete_question_index(db, kb, source_id)
    except Exception:
        logger.warning('Question metadata removed but index row %s could not be deleted', source_id)
    return {'deleted': body.question_id}


@router.post('/chunks/by-id/{chunk_id}/questions/regenerate')
async def regenerate_generated_questions(tenant_id: UUID, chunk_id: UUID,
                                         principal: Principal = Depends(get_principal),
                                         db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    try:
        kb, chunk, items, stale = await chunk_service.regenerate_questions(db, tenant_id, user.id, chunk_id)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.rollback()
    try:
        await chunk_service.sync_chunk_index(db, kb, chunk, stale)
        status = 'ready'
    except Exception:
        logger.exception('Generated questions replaced but chunk %s re-index failed', chunk_id)
        status = 'failed'
    db.rollback()
    with db.begin():
        current = db.get(KnowledgeChunkRecord, chunk_id)
        if current is not None:
            current.index_status = status
    return {'items': items, 'index_status': status}


@router.get('/documents/{document_id}/download')
async def download_document(tenant_id: UUID, document_id: UUID, principal: Principal = Depends(get_principal),
                            db: Session = Depends(get_database_session)) -> Response:
    user = _user(db, principal, tenant_id)
    kb, doc = service.readable_document(db, tenant_id, user.id, document_id)
    from nexus_platform.persistence.models import KnowledgeDocumentVersionRecord
    version = db.get(KnowledgeDocumentVersionRecord, doc.current_version_id or doc.latest_version_id)
    if version is None:
        raise NotFound('Document has no stored file')
    data = await stores.blob_store_for(db, kb).get(version.blob_key)
    from urllib.parse import quote
    # ASCII fallback for old clients; the UTF-8 name goes in filename* (RFC 6266).
    quoted = ''.join(ch if 32 <= ord(ch) < 127 and ch not in '"\\' else '_' for ch in doc.filename)
    return Response(data, media_type=version.mime or 'application/octet-stream', headers={
        'Content-Disposition': f'attachment; filename="{quoted}"; filename*=UTF-8\'\'{quote(doc.filename)}'})


@router.get('/documents/{document_id}/preview')
async def preview_document(tenant_id: UUID, document_id: UUID, principal: Principal = Depends(get_principal),
                           db: Session = Depends(get_database_session)) -> Response:
    """WeKnora inline preview: same bytes as download, ``Content-Disposition: inline``."""
    user = _user(db, principal, tenant_id)
    kb, doc = service.readable_document(db, tenant_id, user.id, document_id)
    version = db.get(KnowledgeDocumentVersionRecord, doc.current_version_id or doc.latest_version_id)
    if version is None:
        raise NotFound('Document has no stored file')
    data = await stores.blob_store_for(db, kb).get(version.blob_key)
    from urllib.parse import quote
    quoted = ''.join(ch if 32 <= ord(ch) < 127 and ch not in '"\\' else '_' for ch in doc.filename)
    return Response(data, media_type=version.mime or 'application/octet-stream', headers={
        'Content-Disposition': f'inline; filename="{quoted}"; filename*=UTF-8\'\'{quote(doc.filename)}',
        'Cache-Control': 'private, no-store'})


class BatchDownloadInput(BaseModel):
    ids: list[UUID] = Field(min_length=1, max_length=200)


def _download_safe_name(filename: str) -> str:
    """WeKnora's ZIP entry name sanitizer (Windows-illegal characters, reserved names, 180-byte stem)."""
    base = filename.replace('\\', '/').rsplit('/', 1)[-1]
    base = ''.join('_' if ch in '<>:"/\\|?*' or ord(ch) < 32 else ch for ch in base).strip(' .')
    if not base:
        base = 'document'
    suffix = PurePosixPath(base).suffix
    if len(suffix) > 20:
        suffix = ''
    stem = base[:-len(suffix)] if suffix else base
    stem = stem[:180].rstrip(' .') or 'document'
    reserved = stem.split('.')[0].upper()
    if reserved in {'CON', 'PRN', 'AUX', 'NUL'} or (len(reserved) == 4 and reserved[:3] in {'COM', 'LPT'}
                                                     and reserved[3] in '123456789'):
        stem = '_' + stem
    return stem + suffix


def _download_folder_path(folder: str) -> str:
    parts, total = [], 0
    for raw in folder.replace('\\', '/').split('/'):
        part = ''.join('_' if ch in '<>:"/\\|?*' or ord(ch) < 32 else ch for ch in raw).strip(' .')
        if not part or part in ('.', '..'):
            continue
        part = part[:80].rstrip(' .')
        if not part:
            continue
        reserved = part.split('.')[0].upper()
        if reserved in {'CON', 'PRN', 'AUX', 'NUL'} or (len(reserved) == 4 and reserved[:3] in {'COM', 'LPT'}
                                                         and reserved[3] in '123456789'):
            part = '_' + part
        if total + len(part.encode()) + 1 > 160:
            break
        parts.append(part)
        total += len(part.encode()) + 1
    return '/'.join(parts)


def _unique_zip_name(folder: str, filename: str, used: set[str]) -> str:
    base = _download_safe_name(filename)
    suffix = PurePosixPath(base).suffix
    stem = base[:-len(suffix)] if suffix else base
    folder = _download_folder_path(folder)
    name = f'{folder}/{base}' if folder else base
    index = 2
    while name.lower() in used:
        candidate = f'{stem} ({index}){suffix}'
        name = f'{folder}/{candidate}' if folder else candidate
        index += 1
    used.add(name.lower())
    return name


@router.post('/bases/{kb_id}/documents/batch-download')
@router.post('/bases/{kb_id}/batch-download')
@admin_router.post('/bases/{kb_id}/documents/batch-download')
async def batch_download_documents(tenant_id: UUID, kb_id: UUID, body: BatchDownloadInput,
                                   principal: Principal = Depends(get_principal),
                                   db: Session = Depends(get_database_session)) -> Response:
    """Build one ZIP from up to 200 original files (total 512 MiB; at most four archives at a time)."""
    if not _batch_download_slots.acquire(blocking=False):
        raise HTTPException(status_code=429, detail='Too many batch downloads; retry shortly')
    try:
        user = _user(db, principal, tenant_id)
        kb = access.maintainable_base(db, kb_id, tenant_id, user.id)
        ids = list(dict.fromkeys(body.ids))
        docs = list(db.scalars(select(KnowledgeDocumentRecord).where(
            KnowledgeDocumentRecord.id.in_(ids), KnowledgeDocumentRecord.kb_id == kb.id,
            KnowledgeDocumentRecord.status == 'active')))
        by_id = {doc.id: doc for doc in docs}
        if any(doc_id not in by_id for doc_id in ids):
            raise NotFound('Some documents do not exist or do not belong to this knowledge base')
        blob = stores.blob_store_for(db, kb)
        archive = io.BytesIO()
        used: set[str] = set()
        total = 0
        written = 0
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_STORED) as zf:
            for doc_id in ids:
                doc = by_id[doc_id]
                version = db.get(KnowledgeDocumentVersionRecord, doc.current_version_id or doc.latest_version_id)
                if version is None or not version.blob_key:
                    continue
                data = await blob.get(version.blob_key)
                total += len(data)
                if total > 512 * 1024 * 1024:
                    raise ValueError('the selected files exceed 512 MiB; download them in batches')
                zf.writestr(_unique_zip_name(doc.folder_path or '', doc.filename, used), data)
                written += 1
        if written == 0:
            raise ValueError('the selected documents have no original file to download')
        filename = f'knowledge-files-{datetime.now().strftime("%Y%m%d-%H%M%S")}.zip'
        return Response(archive.getvalue(), media_type='application/zip', headers={
            'Content-Disposition': f'attachment; filename="{filename}"',
            'Cache-Control': 'private, no-store'})
    finally:
        _batch_download_slots.release()


@router.post('/documents/{document_id}/retry')
def retry_document(tenant_id: UUID, document_id: UUID, principal: Principal = Depends(get_principal),
                   db: Session = Depends(get_database_session)) -> dict[str, Any]:
    with db.begin():
        user = _user(db, principal, tenant_id)
        version = service.retry_document(db, tenant_id, user.id, document_id)
    return service.version_view(version)


@router.delete('/documents/{document_id}', status_code=204)
def delete_document(tenant_id: UUID, document_id: UUID, principal: Principal = Depends(get_principal),
                    db: Session = Depends(get_database_session)) -> Response:
    with db.begin():
        user = _user(db, principal, tenant_id)
        service.delete_document(db, tenant_id, user.id, document_id)
    return Response(status_code=204)


# ---------------------------------------------------------------- image gallery (K4.2)

def _gallery_contract(user) -> dict[str, Any]:
    """Resolve the gallery contract from the caller's saved preferences.

    WeKnora merges system -> KB -> user tiers; Nexus currently stores the user
    tier in ``users.preferences.gallery``.  The merge function already accepts
    the other tiers, so wiring them later does not change this response shape.
    """
    tier = (user.preferences or {}).get('gallery')
    return image_registry.resolve_gallery_config(user=tier)


def _json_object_query(raw: str) -> dict[str, Any] | None:
    """Parse an optional JSON query parameter; malformed values are ignored like WeKnora."""
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _image_response(items: list[dict[str, Any]], total: int, tenant_id: UUID,
                    page: int, page_size: int) -> dict[str, Any]:
    prefix = f'/api/v1/tenants/{tenant_id}/knowledge/'
    rows = [{**item, 'url': prefix + item['url']} for item in items]
    return {'success': True, 'data': rows, 'items': rows, 'total': total,
            'page': page, 'page_size': page_size}


@router.get('/bases/{kb_id}/images')
def list_images(tenant_id: UUID, kb_id: UUID, keyword: str = Query('', max_length=200),
                search_in: str = Query('', max_length=4000),
                attr_filters: str = Query('', max_length=20000),
                attr_rules: str = Query('', max_length=20000),
                knowledge_ids: str = Query('', max_length=4000), offset: int = Query(0, ge=0),
                limit: int = Query(20, ge=1, le=1000), page: int | None = Query(None, ge=1),
                page_size: int | None = Query(None, ge=1, le=1000),
                is_enabled: bool | None = None, sort_by: str = Query('', max_length=80),
                sort_order: Literal['asc', 'desc'] = 'desc',
                principal: Principal = Depends(get_principal),
                db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """WeKnora image list (``page/page_size``); the old ``offset/limit`` pair still works.

    Attribute ids are validated against the resolved gallery contract: search,
    sort and filter fields the contract does not expose are silently dropped,
    exactly as WeKnora's handler does.
    """
    from nexus_platform.knowledge import media
    user = _user(db, principal, tenant_id)
    kb = access.readable_base(db, kb_id, tenant_id, user.id)
    ids = []
    for value in knowledge_ids.split(','):
        try:
            ids.append(UUID(value))
        except ValueError:
            continue
        if len(ids) >= 50:
            break
    contract = _gallery_contract(user)
    normalized = image_registry.constrain_gallery_filter(
        contract,
        search_in=[value.strip() for value in search_in.split(',') if value.strip()],
        sort_by=sort_by, attr_filters=_json_object_query(attr_filters),
        attr_rules=_json_object_query(attr_rules))
    size = page_size or limit
    start = (page - 1) * size if page is not None else offset
    items, total = media.list_images(
        db, kb, keyword=keyword, document_ids=ids or None, offset=start, limit=size,
        enabled=is_enabled, sort_by=normalized['sort_by'], sort_order=sort_order,
        search_in=normalized['search_in'], attr_filters=normalized['attr_filters'],
        attr_rules=normalized['attr_rules'])
    current_page = page or (start // size + 1)
    return _image_response(items, total, tenant_id, current_page, size)


class ImageListInput(BaseModel):
    keyword: str = Field('', max_length=200)
    search_in: list[str] = Field(default_factory=list, max_length=50)
    sort_by: str = Field('', max_length=80)
    sort_order: Literal['asc', 'desc'] = 'desc'
    is_enabled: bool | None = None
    knowledge_ids: list[UUID] = Field(default_factory=list, max_length=1000)
    attr_filters: dict[str, list[str]] | None = None
    attr_rules: dict[str, dict[str, str]] | None = None
    page: int = Field(1, ge=1)
    page_size: int = Field(30, ge=1, le=1000)


@router.post('/bases/{kb_id}/images')
def list_images_post(tenant_id: UUID, kb_id: UUID, body: ImageListInput,
                     principal: Principal = Depends(get_principal),
                     db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """WeKnora body variant of the image list, so knowledge_ids is not capped by URL length."""
    from nexus_platform.knowledge import media
    user = _user(db, principal, tenant_id)
    kb = access.readable_base(db, kb_id, tenant_id, user.id)
    contract = _gallery_contract(user)
    normalized = image_registry.constrain_gallery_filter(
        contract, search_in=body.search_in, sort_by=body.sort_by,
        attr_filters=body.attr_filters, attr_rules=body.attr_rules)
    offset = (body.page - 1) * body.page_size
    items, total = media.list_images(
        db, kb, keyword=body.keyword, document_ids=body.knowledge_ids or None,
        offset=offset, limit=body.page_size, enabled=body.is_enabled,
        sort_by=normalized['sort_by'], sort_order=body.sort_order,
        search_in=normalized['search_in'], attr_filters=normalized['attr_filters'],
        attr_rules=normalized['attr_rules'])
    return _image_response(items, total, tenant_id, body.page, body.page_size)


@router.get('/bases/{kb_id}/gallery-config')
def get_gallery_config(tenant_id: UUID, kb_id: UUID, principal: Principal = Depends(get_principal),
                       db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Self-describing gallery contract: builtin asset fields plus observed attributes."""
    user = _user(db, principal, tenant_id)
    access.readable_base(db, kb_id, tenant_id, user.id)
    return {'success': True, 'data': _gallery_contract(user)}


@router.get('/image-attrs/schema')
def get_image_attrs_schema(tenant_id: UUID, principal: Principal = Depends(get_principal),
                           db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Global image attribute registry. Nexus does not observe attributes yet, so the list is empty."""
    _user(db, principal, tenant_id)
    return _image_attrs_schema()


def _image_attrs_schema() -> dict[str, Any]:
    """WeKnora's declared attribute registry (static until Nexus observes images)."""
    return {'success': True, 'data': image_registry.image_attr_schema()}


@router.get('/image-pipelines')
def get_image_pipelines(tenant_id: UUID, principal: Principal = Depends(get_principal),
                        db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Global image pipeline registry; Nexus has no dedicated image pipeline yet."""
    _user(db, principal, tenant_id)
    return _image_pipelines()


def _image_pipelines() -> dict[str, Any]:
    return {'success': True, 'data': image_registry.image_pipelines()}


@router.post('/image-pipelines/validate')
def validate_image_pipelines(tenant_id: UUID, body: dict[str, Any],
                             principal: Principal = Depends(get_principal),
                             db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """No pipeline rules exist in Nexus, so any submitted tunables are valid."""
    _user(db, principal, tenant_id)
    return _validate_image_pipelines(body)


def _validate_image_pipelines(body: dict[str, Any]) -> dict[str, Any]:
    """Evaluate the chosen pipeline's rules without saving anything."""
    violations = image_registry.validate_image_pipeline(body.get('pipeline_id'), body.get('params'))
    return {'success': True, 'data': {'valid': not violations, 'violations': violations}}


@global_router.get('/image-attrs/schema')
def global_image_attrs_schema(principal: Principal = Depends(get_principal)) -> dict[str, Any]:
    """WeKnora ``GET /api/v1/image-attrs/schema`` (global, authenticated)."""
    return _image_attrs_schema()


@global_router.get('/image-pipelines')
def global_image_pipelines(principal: Principal = Depends(get_principal)) -> dict[str, Any]:
    """WeKnora ``GET /api/v1/image-pipelines`` (global, authenticated)."""
    return _image_pipelines()


@global_router.post('/image-pipelines/validate')
def global_validate_image_pipelines(body: dict[str, Any],
                                    principal: Principal = Depends(get_principal)) -> dict[str, Any]:
    """WeKnora ``POST /api/v1/image-pipelines/validate`` (global, authenticated)."""
    return _validate_image_pipelines(body)


# ---------------------------------------------------------------- organization (K5)

class TagInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    color: str = Field('', max_length=32)
    sort_order: int = 0


class TagUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    color: str | None = Field(None, max_length=32)
    sort_order: int | None = None


class OrganizeInput(BaseModel):
    ids: list[UUID] = Field(min_length=1, max_length=500)
    tag_ids: list[UUID] | None = None
    folder_path: str | None = Field(None, max_length=1024)
    custom_metadata: dict[str, str] | None = None


class FolderRenameInput(BaseModel):
    source: str = Field(min_length=1, max_length=1024)
    target: str = Field(max_length=1024)


class TagBatchInput(BaseModel):
    updates: dict[UUID, list[UUID]] = Field(max_length=500)


@router.get('/bases/{kb_id}/tags')
def list_tags(tenant_id: UUID, kb_id: UUID, keyword: str = Query('', max_length=100),
              principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    user = _user(db, principal, tenant_id)
    return {'items': organize.list_tags(db, tenant_id, user.id, kb_id, keyword)}


@router.post('/bases/{kb_id}/tags', status_code=201)
def create_tag(tenant_id: UUID, kb_id: UUID, body: TagInput, principal: Principal = Depends(get_principal),
               db: Session = Depends(get_database_session)):
    with db.begin():
        user = _user(db, principal, tenant_id)
        return organize.tag_view(organize.create_tag(db, tenant_id, user.id, kb_id, name=body.name, color=body.color,
                                                     sort_order=body.sort_order))


@router.put('/bases/{kb_id}/tags/{tag_id}')
def update_tag(tenant_id: UUID, kb_id: UUID, tag_id: UUID, body: TagUpdate, principal: Principal = Depends(get_principal),
               db: Session = Depends(get_database_session)):
    with db.begin():
        user = _user(db, principal, tenant_id)
        return organize.tag_view(organize.update_tag(db, tenant_id, user.id, kb_id, tag_id, body.model_dump(exclude_unset=True)))


@router.delete('/bases/{kb_id}/tags/{tag_id}')
def delete_tag(tenant_id: UUID, kb_id: UUID, tag_id: UUID, force: bool = False,
               principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    with db.begin():
        user = _user(db, principal, tenant_id)
        return {'removed_from': organize.delete_tag(db, tenant_id, user.id, kb_id, tag_id, force=force)}


@router.patch('/bases/{kb_id}/documents')
def organize_documents(tenant_id: UUID, kb_id: UUID, body: OrganizeInput, principal: Principal = Depends(get_principal),
                       db: Session = Depends(get_database_session)):
    """Set tags, folder and/or custom metadata of documents; only the fields sent change."""
    changes = body.model_dump(exclude_unset=True, exclude={'ids'})
    with db.begin():
        user = _user(db, principal, tenant_id)
        return {'updated': organize.organize_documents(db, tenant_id, user.id, kb_id, body.ids, changes)}


@router.put('/document-tags')
def set_document_tags(tenant_id: UUID, body: TagBatchInput, principal: Principal = Depends(get_principal),
                      db: Session = Depends(get_database_session)):
    """WeKnora batch tagging: each document gets exactly the listed tags (write access to its base is checked)."""
    with db.begin():
        user = _user(db, principal, tenant_id)
        updates = {str(k): [str(t) for t in v] for k, v in body.updates.items()}
        return {'updated': organize.add_tags(db, tenant_id, user.id, updates)}


@router.get('/bases/{kb_id}/folders')
@admin_router.get('/bases/{kb_id}/folders')
def get_folders(tenant_id: UUID, kb_id: UUID, principal: Principal = Depends(get_principal),
                db: Session = Depends(get_database_session)):
    user = _user(db, principal, tenant_id)
    return organize.folder_tree(db, tenant_id, user.id, kb_id)


@router.put('/bases/{kb_id}/folders')
@admin_router.put('/bases/{kb_id}/folders')
def rename_folder(tenant_id: UUID, kb_id: UUID, body: FolderRenameInput, principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_database_session)):
    with db.begin():
        user = _user(db, principal, tenant_id)
        return {'moved': organize.rename_folder(db, tenant_id, user.id, kb_id, body.source, body.target)}


class FolderCreateInput(BaseModel):
    path: str = Field(min_length=1, max_length=1024)


@router.post('/bases/{kb_id}/folders', status_code=201)
@admin_router.post('/bases/{kb_id}/folders', status_code=201)
def create_folder(tenant_id: UUID, kb_id: UUID, body: FolderCreateInput, principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_database_session)):
    """Create an empty document directory under the current knowledge base."""
    with db.begin():
        user = _user(db, principal, tenant_id)
        return {'path': organize.create_folder(db, tenant_id, user.id, kb_id, body.path)}


@router.put('/bases/{kb_id}/pin')
def pin_base(tenant_id: UUID, kb_id: UUID, principal: Principal = Depends(get_principal),
             db: Session = Depends(get_database_session)):
    with db.begin():
        user = _user(db, principal, tenant_id)
        return {'is_pinned': organize.toggle_pin(db, tenant_id, user.id, kb_id)}


# ---------------------------------------------------------------- FAQ (K3)

class FaqEntryInput(BaseModel):
    standard_question: str = Field(max_length=2000)
    similar_questions: list[str] = Field(default_factory=list, max_length=200)
    negative_questions: list[str] = Field(default_factory=list, max_length=200)
    answers: list[str] = Field(default_factory=list, max_length=50)
    category: str = Field('', max_length=200)
    tag_id: UUID | None = None
    answer_strategy: Literal['all', 'first'] = 'all'
    is_enabled: bool = True
    is_recommended: bool = False


class FaqFieldChange(BaseModel):
    """One FAQ entry field change used by the WeKnora by-id/by-tag batch body."""

    is_enabled: bool | None = None
    is_recommended: bool | None = None
    tag_id: UUID | None = None


class FaqImportInput(BaseModel):
    entries: list[dict[str, Any]] = Field(max_length=faq_service.MAX_IMPORT)
    mode: Literal['append', 'replace'] = 'append'


class FaqImportDisplayInput(BaseModel):
    display_status: Literal['open', 'close']


class FaqFieldsInput(BaseModel):
    """Legacy Nexus ``ids`` body and WeKnora ``entry_ids`` body (1-20) in one request model."""

    ids: list[UUID] | None = Field(default=None, min_length=1, max_length=2000)
    entry_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=20)
    is_enabled: bool | None = None
    is_recommended: bool | None = None
    tag_id: UUID | None = None


class FaqIdsInput(BaseModel):
    ids: list[UUID] | None = Field(default=None, min_length=1, max_length=2000)
    entry_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=20)


class FaqTagBatchInput(BaseModel):
    """WeKnora ``PUT /faq/entries/tags``: ``{entry_id: tag_id or null}``."""

    updates: dict[UUID, UUID | None] = Field(min_length=1)


class FaqFieldsByTagInput(BaseModel):
    """WeKnora ``PUT /faq/entries/fields``: apply changes by entry id or by tag id."""

    by_id: dict[UUID, FaqFieldChange] = Field(default_factory=dict)
    by_tag: dict[UUID, FaqFieldChange] = Field(default_factory=dict)
    exclude_ids: list[UUID] = Field(default_factory=list, max_length=2000)


class FaqSimilarQuestionsInput(BaseModel):
    similar_questions: list[str] = Field(min_length=1, max_length=200)


def _faq_ids(body: FaqIdsInput) -> list[UUID]:
    ids = body.entry_ids if body.entry_ids is not None else body.ids
    if not ids:
        raise ValueError('ids or entry_ids is required')
    return ids


@router.get('/bases/{kb_id}/faq/entries')
def list_faq_entries(tenant_id: UUID, kb_id: UUID, keyword: str = Query('', max_length=200),
                     tag_ids: str = Query('', max_length=2000), is_enabled: bool | None = None,
                     offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=200),
                     page: int | None = Query(None, ge=1), page_size: int | None = Query(None, ge=1, le=200),
                     principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    """FAQ entries; WeKnora sends ``page/page_size`` while the old ``offset/limit`` pair still works."""
    user = _user(db, principal, tenant_id)
    size = page_size or limit
    start = (page - 1) * size if page is not None else offset
    rows, total = faq_service.list_entries(db, tenant_id, user.id, kb_id, keyword=keyword, enabled=is_enabled,
                                           tag_ids=[t for t in tag_ids.split(',') if t], offset=start, limit=size)
    data = [faq_service.view(row) for row in rows]
    return {'success': True, 'data': data, 'items': data, 'total': total,
            'page': page or (start // size + 1), 'page_size': size}


@router.post('/bases/{kb_id}/faq/entries', status_code=201)
def create_faq_entry(tenant_id: UUID, kb_id: UUID, body: FaqEntryInput, principal: Principal = Depends(get_principal),
                     db: Session = Depends(get_database_session)):
    with db.begin():
        user = _user(db, principal, tenant_id)
        row, notes = faq_service.create_entry(db, tenant_id, user.id, kb_id, body.model_dump())
        result = faq_service.view(row)
    return {**result, 'notes': notes}


@router.post('/bases/{kb_id}/faq/entry')
def create_faq_entry_singular(tenant_id: UUID, kb_id: UUID, body: FaqEntryInput,
                              principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    """WeKnora singular create path; the response is ``{success, data}``."""
    with db.begin():
        user = _user(db, principal, tenant_id)
        row, notes = faq_service.create_entry(db, tenant_id, user.id, kb_id, body.model_dump())
        result = faq_service.view(row)
    return {'success': True, 'data': {**result, 'notes': notes}}


@router.get('/bases/{kb_id}/faq/entries/export')
def export_faq_entries(tenant_id: UUID, kb_id: UUID, format: Literal['csv', 'json'] = 'csv',
                       principal: Principal = Depends(get_principal),
                       db: Session = Depends(get_database_session)):
    """WeKnora path for the FAQ export (``/faq/entries/export``); ``/faq/export`` stays for old clients."""
    return export_faq(tenant_id, kb_id, format, principal, db)


@router.get('/bases/{kb_id}/faq/entries/{entry_id}')
def get_faq_entry(tenant_id: UUID, kb_id: UUID, entry_id: UUID, principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_database_session)):
    user = _user(db, principal, tenant_id)
    return {'success': True, 'data': faq_service.view(faq_service.get_entry(db, tenant_id, user.id, kb_id, entry_id))}


@router.put('/bases/{kb_id}/faq/entries/tags')
def update_faq_tags(tenant_id: UUID, kb_id: UUID, body: FaqTagBatchInput,
                    principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    with db.begin():
        user = _user(db, principal, tenant_id)
        updated = faq_service.batch_tag_ids(db, tenant_id, user.id, kb_id, body.updates)
    return {'success': True, 'updated': updated}


@router.put('/bases/{kb_id}/faq/entries/fields')
def update_faq_fields_by_id_or_tag(tenant_id: UUID, kb_id: UUID, body: FaqFieldsByTagInput,
                                   principal: Principal = Depends(get_principal),
                                   db: Session = Depends(get_database_session)):
    if not body.by_id and not body.by_tag:
        raise ValueError('by_id or by_tag must not be empty')
    with db.begin():
        user = _user(db, principal, tenant_id)
        updated = 0
        for entry_id, change in body.by_id.items():
            changes = change.model_dump(exclude_unset=True)
            if changes:
                updated += faq_service.batch_fields(db, tenant_id, user.id, kb_id, [entry_id], changes)
        if body.by_tag:
            by_tag = {tag_id: change.model_dump(exclude_unset=True) for tag_id, change in body.by_tag.items()}
            updated += faq_service.batch_fields_by_tag(db, tenant_id, user.id, kb_id, by_tag, body.exclude_ids)
    return {'success': True, 'updated': updated}


@router.put('/bases/{kb_id}/faq/entries/{entry_id}')
def update_faq_entry(tenant_id: UUID, kb_id: UUID, entry_id: UUID, body: FaqEntryInput,
                     principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    with db.begin():
        user = _user(db, principal, tenant_id)
        row, notes = faq_service.update_entry(db, tenant_id, user.id, kb_id, entry_id, body.model_dump(exclude_unset=True))
        result = faq_service.view(row)
    return {**result, 'notes': notes}


@router.post('/bases/{kb_id}/faq/entries/{entry_id}/similar-questions')
def add_faq_similar_questions(tenant_id: UUID, kb_id: UUID, entry_id: UUID, body: FaqSimilarQuestionsInput,
                              principal: Principal = Depends(get_principal),
                              db: Session = Depends(get_database_session)):
    with db.begin():
        user = _user(db, principal, tenant_id)
        row = faq_service.add_similar_questions(db, tenant_id, user.id, kb_id, entry_id, body.similar_questions)
        result = faq_service.view(row)
    return {'success': True, 'data': result}


@router.patch('/bases/{kb_id}/faq/entries')
def update_faq_fields(tenant_id: UUID, kb_id: UUID, body: FaqFieldsInput, principal: Principal = Depends(get_principal),
                      db: Session = Depends(get_database_session)):
    ids = body.entry_ids if body.entry_ids is not None else body.ids
    if not ids:
        raise ValueError('ids or entry_ids is required')
    if body.entry_ids is not None and len(set(body.entry_ids)) != len(body.entry_ids):
        raise ValueError('entry_ids must not contain duplicates')
    changes = body.model_dump(exclude_unset=True, exclude={'ids', 'entry_ids'})
    if body.entry_ids is not None and not changes:
        raise ValueError('at least one field must be provided')
    with db.begin():
        user = _user(db, principal, tenant_id)
        return {'success': True, 'updated': faq_service.batch_fields(db, tenant_id, user.id, kb_id, ids, changes)}


@router.post('/bases/{kb_id}/faq/entries/delete')
def delete_faq_entries(tenant_id: UUID, kb_id: UUID, body: FaqIdsInput, principal: Principal = Depends(get_principal),
                       db: Session = Depends(get_database_session)):
    with db.begin():
        user = _user(db, principal, tenant_id)
        return {'success': True, 'deleted': faq_service.delete_entries(db, tenant_id, user.id, kb_id, _faq_ids(body))}


@router.delete('/bases/{kb_id}/faq/entries')
def delete_faq_entries_rest(tenant_id: UUID, kb_id: UUID, body: FaqIdsInput,
                            principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    with db.begin():
        user = _user(db, principal, tenant_id)
        deleted = faq_service.delete_entries(db, tenant_id, user.id, kb_id, _faq_ids(body))
    return {'success': True, 'deleted': deleted}


@router.post('/bases/{kb_id}/faq/import')
def import_faq(tenant_id: UUID, kb_id: UUID, body: FaqImportInput, principal: Principal = Depends(get_principal),
               db: Session = Depends(get_database_session)):
    with db.begin():
        user = _user(db, principal, tenant_id)
        return faq_service.import_entries(db, tenant_id, user.id, kb_id, body.entries, body.mode)


@router.post('/bases/{kb_id}/faq/import-file')
async def import_faq_file(tenant_id: UUID, kb_id: UUID, file: UploadFile = File(...), mode: str = Form('append'),
                          principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    """Import a WeKnora-format CSV (columns 分类, 问题, 相似问题, 反例问题, 机器人回答, 是否全部回复, 是否停用)."""
    from nexus_knowledge import faq as faq_rules
    data = await file.read(knowledge_settings().max_upload_mb * 1024 * 1024 + 1)
    rows = faq_rules.parse_csv(data)
    with db.begin():
        user = _user(db, principal, tenant_id)
        return faq_service.import_entries(db, tenant_id, user.id, kb_id, rows, mode)



@router.get('/bases/{kb_id}/faq/import/last-result')
def get_faq_last_import_result(tenant_id: UUID, kb_id: UUID,
                               principal: Principal = Depends(get_principal),
                               db: Session = Depends(get_database_session)):
    """WeKnora keeps the last import result so the result card survives a refresh."""
    user = _user(db, principal, tenant_id)
    result = faq_service.last_import_result(db, tenant_id, user.id, kb_id)
    return {'success': True, 'data': result}


@router.put('/bases/{kb_id}/faq/import/last-result/display')
def update_faq_import_result_display(tenant_id: UUID, kb_id: UUID, body: FaqImportDisplayInput,
                                     principal: Principal = Depends(get_principal),
                                     db: Session = Depends(get_database_session)):
    """Open or close the last FAQ import result card (WeKnora ``display_status``)."""
    with db.begin():
        user = _user(db, principal, tenant_id)
        return {'success': True,
                'data': faq_service.set_import_result_display(db, tenant_id, user.id, kb_id, body.display_status)}


@router.get('/bases/{kb_id}/faq/export')
def export_faq(tenant_id: UUID, kb_id: UUID, format: Literal['csv', 'json'] = 'csv',
               principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    from nexus_knowledge import faq as faq_rules
    user = _user(db, principal, tenant_id)
    rows = faq_service.export_entries(db, tenant_id, user.id, kb_id)
    if format == 'json':
        import json as _json
        return Response(_json.dumps(rows, ensure_ascii=False, indent=2).encode(), media_type='application/json',
                        headers={'Content-Disposition': 'attachment; filename="faq.json"'})
    return Response(faq_rules.to_csv(rows), media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition': 'attachment; filename="faq.csv"'})


@router.post('/bases/{kb_id}/faq/retry')
def retry_faq_index(tenant_id: UUID, kb_id: UUID, principal: Principal = Depends(get_principal),
                    db: Session = Depends(get_database_session)):
    with db.begin():
        user = _user(db, principal, tenant_id)
        return {'retried': faq_service.retry_failed(db, tenant_id, user.id, kb_id)}


class FaqSearchInput(BaseModel):
    query_text: str = Field(min_length=1, max_length=2000)
    match_count: int = Field(10, ge=1, le=50)


@router.post('/bases/{kb_id}/faq/search')
async def search_faq(tenant_id: UUID, kb_id: UUID, body: FaqSearchInput, request: Request,
                     principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    """Search one FAQ base; hits carry the entry, the score and the channels that matched."""
    user = _user(db, principal, tenant_id)
    access.readable_base(db, kb_id, tenant_id, user.id)
    factory = getattr(request.app.state, 'session_factory', None) or sessionmaker(
        bind=db.get_bind(), expire_on_commit=False, autoflush=False)
    result = await knowledge_search.search(factory, db, tenant_id, user.id, body.query_text, limit=body.match_count,
                                           requested=[kb_id])
    db.commit()
    return {'items': [knowledge_search.hit_view(hit) for hit in result.hits], 'degraded': result.degraded}


# ---------------------------------------------------------------- chunking and parser engines (K4)

def _parser_probe_client(url: str) -> httpx.AsyncClient:
    """Controlled client for parser availability probes (address checks, no redirects)."""
    from nexus_runtimes.native.models.network import provider_client
    return provider_client(url, timeout=12)

class ChunkingPreviewInput(BaseModel):
    text: str = Field(min_length=1, max_length=64 * 1024)
    chunking_config: dict[str, Any] = Field(default_factory=dict)


@router.post('/chunk-preview')
def preview_chunking(tenant_id: UUID, body: ChunkingPreviewInput, principal: Principal = Depends(get_principal),
                     db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Run the chunker over sample text without storing anything (the editor's chunking debug panel)."""
    from nexus_knowledge.ingest import chunk as chunking
    from nexus_knowledge.ingest.parse import parse_markdown
    _user(db, principal, tenant_id)
    raw = body.chunking_config
    config = chunking.ChunkConfig.from_settings(
        int(raw.get('chunk_size') or chunking.DEFAULT_SIZE), int(raw.get('chunk_overlap') or 0),
        {'strategy': raw.get('strategy') or 'auto', 'separators': raw.get('separators') or [],
         'enable_parent_child': raw.get('enable_parent_child'), 'parent_chunk_size': raw.get('parent_chunk_size'),
         'child_chunk_size': raw.get('child_chunk_size')})
    return {'success': True, 'data': chunking.preview(parse_markdown(body.text), config)}


@router.get('/parser-engines')
async def list_parser_engines(tenant_id: UUID, check: bool = Query(False), principal: Principal = Depends(get_principal),
                              db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Parser engines with file types and state; ``check=true`` probes external engines (owner/admin)."""
    from nexus_knowledge.ingest.parse import SUPPORTED_SUFFIXES
    from nexus_platform.knowledge import media, parsers
    user = _user(db, principal, tenant_id)
    builtin_types = sorted(s.lstrip('.') for s in SUPPORTED_SUFFIXES | media.media_suffixes())
    config = parsers.load_config(db, tenant_id)
    if check:
        require_membership(db, tenant_id, user.id, roles=ADMIN_ROLES)
        data = await parsers.checked_engine_list(config, builtin_types, _parser_probe_client)
    else:
        data = parsers.engine_list(config, builtin_types)
    return {'data': data, 'docreader_addr': 'in-process', 'docreader_transport': 'process', 'connected': True}


@router.post('/parser-engines/check')
async def check_parser_engines(tenant_id: UUID, body: dict[str, Any], principal: Principal = Depends(get_principal),
                               db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Probe a draft parser configuration without saving it (WeKnora ``parser-engines/check``)."""
    from nexus_knowledge.ingest.parse import SUPPORTED_SUFFIXES
    from nexus_platform.knowledge import media, parsers
    user = _user(db, principal, tenant_id)
    builtin_types = sorted(s.lstrip('.') for s in SUPPORTED_SUFFIXES | media.media_suffixes())
    data = await parsers.check_config(db, tenant_id, user.id, body, _parser_probe_client, builtin_types)
    return {'data': data, 'docreader_addr': 'in-process', 'docreader_transport': 'process', 'connected': True}


@router.get('/parser-engine-config')
def get_parser_engine_config(tenant_id: UUID, principal: Principal = Depends(get_principal),
                             db: Session = Depends(get_database_session)) -> dict[str, Any]:
    from nexus_platform.knowledge import parsers
    user = _user(db, principal, tenant_id)
    return {'data': parsers.masked_config(db, tenant_id, user.id)}


@router.put('/parser-engine-config')
def put_parser_engine_config(tenant_id: UUID, body: dict[str, Any], principal: Principal = Depends(get_principal),
                             db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Replace the external engine settings of the space (owners and admins). Secrets are write-only."""
    from nexus_platform.knowledge import parsers
    with db.begin():
        user = _user(db, principal, tenant_id)
        return {'data': parsers.save_config(db, tenant_id, user.id, body)}


# ---------------------------------------------------------------- retrieval test

class SearchInput(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    kb_ids: list[UUID] | None = None
    limit: int = Field(8, ge=1, le=knowledge_search.MAX_LIMIT)
    tag_ids: list[UUID] = Field(default_factory=list, max_length=50)
    folder_path: str | None = Field(None, max_length=1024)
    metadata: dict[str, str] = Field(default_factory=dict, max_length=20)
    #: False skips reranking even when the base enables it (retrieval test).
    rerank: bool = True
    vector_weight: float = Field(1.0, ge=0, le=10)
    keyword_weight: float = Field(1.0, ge=0, le=10)


@router.get('/search')
def search_document_files(tenant_id: UUID, keyword: str = Query('', max_length=200),
                          query_text: str = Query('', alias='query', max_length=200),
                          recent: bool = False, file_types: str = Query('', max_length=200),
                          offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100),
                          principal: Principal = Depends(get_principal),
                          db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """WeKnora file search (name/title), distinct from the semantic ``POST /search`` below."""
    text = (keyword or query_text).strip()
    if not text and not recent:
        raise ValueError('missing search keyword: pass ?keyword=... or ?recent=true')
    user = _user(db, principal, tenant_id)
    rows, total = service.search_documents(
        db, tenant_id, user.id, keyword=text, offset=offset, limit=limit,
        file_types=[item for item in file_types.split(',') if item.strip()])
    base_names = {kb.id: kb.name for kb in access.readable_bases(db, tenant_id, user.id)}
    items = []
    for doc in rows:
        view = service.document_view(db, doc)
        kb_name = base_names.get(doc.kb_id, '')
        items.append({**view, 'knowledge_base_id': view['kb_id'], 'knowledge_base_name': kb_name,
                      'kb_name': kb_name})
    return {'success': True, 'items': items, 'data': items, 'total': total,
            'has_more': offset + len(items) < total}


@router.post('/search')
async def search(tenant_id: UUID, body: SearchInput, request: Request, principal: Principal = Depends(get_principal),
                 db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Retrieval test: the same Pre-Filter and fusion as ``search_knowledge``, with per-channel diagnostics."""
    user = _user(db, principal, tenant_id)
    factory = getattr(request.app.state, 'session_factory', None) or sessionmaker(
        bind=db.get_bind(), expire_on_commit=False, autoflush=False)
    result = await knowledge_search.search(factory, db, tenant_id, user.id, body.query, limit=body.limit,
                                           requested=body.kb_ids, vector_weight=body.vector_weight,
                                           keyword_weight=body.keyword_weight, rerank=body.rerank,
                                           include_microsoft_graph=True, doc_filter=organize.DocumentFilter(
                                               tuple(str(t) for t in body.tag_ids),
                                               organize.clean_folder(body.folder_path) if body.folder_path is not None else None,
                                               True, body.metadata))
    db.commit()  # degradation audits
    return {'items': [knowledge_search.hit_view(hit) for hit in result.hits], 'degraded': result.degraded,
            'searched': result.searched, 'ignored': result.ignored, 'rerank': result.rerank}


class HybridSearchInput(BaseModel):
    """WeKnora ``SearchParams`` subset accepted by ``POST /bases/{id}/hybrid-search``."""

    query_text: str = Field('', max_length=2000)
    query_embedding: list[float] | None = None
    vector_threshold: float = Field(0.0, ge=0)
    keyword_threshold: float = Field(0.0, ge=0)
    match_count: int = Field(10, ge=1, le=200)
    disable_keywords_match: bool = False
    disable_vector_match: bool = False
    knowledge_ids: list[UUID] = Field(default_factory=list, max_length=20)
    tag_ids: list[UUID] = Field(default_factory=list, max_length=50)
    only_recommended: bool = False
    rerank: bool | dict[str, Any] = False


class WikiSearchInput(BaseModel):
    """WeKnora ``POST /wiki-search`` body."""

    query: str = Field(min_length=1, max_length=2000)
    knowledge_base_id: UUID | None = None
    knowledge_base_ids: list[UUID] = Field(default_factory=list, max_length=50)
    limit: int = Field(20, ge=1, le=200)


def _hybrid_rerank(value: bool | dict[str, Any]) -> bool:
    if isinstance(value, dict):
        return bool(value.get('enabled', True))
    return bool(value)


def _hybrid_view(hit: knowledge_search.SearchHit) -> dict[str, Any]:
    """Map a fused Nexus hit to WeKnora's SearchResult JSON shape."""
    return {
        'id': hit.chunk_id, 'content': hit.content, 'knowledge_id': hit.document_id,
        'chunk_index': hit.ordinal, 'knowledge_title': hit.filename, 'start_at': 0, 'end_at': 0,
        'seq': hit.ordinal, 'score': hit.score, 'match_type': 0 if hit.ranks.get('vector') or hit.ranks.get('graph') else 1,
        'sub_chunk_id': [], 'metadata': {'channel': 'graph'} if 'graph' in hit.ranks else {}, 'chunk_type': 'text', 'parent_chunk_id': '',
        'image_info': '', 'knowledge_filename': hit.filename, 'knowledge_source': '',
        'knowledge_channel': '', 'knowledge_base_id': hit.kb_id, 'knowledge_description': '',
        'matched_content': hit.content,
    }


async def _hybrid_search(tenant_id: UUID, kb_id: UUID, body: HybridSearchInput, request: Request,
                         principal: Principal, db: Session) -> dict[str, Any]:
    if body.disable_keywords_match and body.disable_vector_match:
        raise ValueError('disable_keywords_match and disable_vector_match cannot both be true')
    if not body.query_text.strip() and body.query_embedding is None:
        raise ValueError('query_text is required')
    if not body.query_text.strip():
        raise ValueError('query_text is required; precomputed query embeddings are not supported yet')
    user = _user(db, principal, tenant_id)
    base = access.readable_base(db, kb_id, tenant_id, user.id)
    graph_mode = base.indexing.get('graph') and (base.settings or {}).get('graph', {}).get('mode') == 'microsoft_graphrag'
    graph_documents = tuple(map(str, body.knowledge_ids)) if graph_mode else ()
    factory = getattr(request.app.state, 'session_factory', None) or sessionmaker(
        bind=db.get_bind(), expire_on_commit=False, autoflush=False)
    result = await knowledge_search.search(
        factory, db, tenant_id, user.id, body.query_text, limit=body.match_count, requested=[kb_id],
        vector_weight=0.0 if body.disable_vector_match else 1.0,
        keyword_weight=0.0 if body.disable_keywords_match else 1.0,
        rerank=_hybrid_rerank(body.rerank), include_microsoft_graph=not body.disable_vector_match,
        doc_filter=organize.DocumentFilter(tag_ids=tuple(str(t) for t in body.tag_ids), document_ids=graph_documents))
    db.commit()
    hits = result.hits
    if body.knowledge_ids:
        wanted = {str(value) for value in body.knowledge_ids}
        hits = [hit for hit in hits if hit.document_id in wanted]
    return {'success': True, 'data': [_hybrid_view(hit) for hit in hits], 'degraded': result.degraded}


@router.post('/bases/{kb_id}/hybrid-search')
async def hybrid_search(tenant_id: UUID, kb_id: UUID, body: HybridSearchInput, request: Request,
                        principal: Principal = Depends(get_principal),
                        db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """WeKnora raw single-base hybrid recall (vector + keyword, optional rerank)."""
    return await _hybrid_search(tenant_id, kb_id, body, request, principal, db)


@router.get('/bases/{kb_id}/hybrid-search')
async def hybrid_search_get(tenant_id: UUID, kb_id: UUID, request: Request,
                            query_text: str = Query('', max_length=2000),
                            match_count: int = Query(10, ge=1, le=200),
                            disable_keywords_match: bool = False, disable_vector_match: bool = False,
                            principal: Principal = Depends(get_principal),
                            db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """GET compatibility variant of the same recall (WeKnora keeps it for old clients)."""
    body = HybridSearchInput(query_text=query_text, match_count=match_count,
                             disable_keywords_match=disable_keywords_match,
                             disable_vector_match=disable_vector_match)
    return await _hybrid_search(tenant_id, kb_id, body, request, principal, db)


def _wiki_search(tenant_id: UUID, body: WikiSearchInput, principal: Principal, db: Session) -> dict[str, Any]:
    from nexus_platform.knowledge import wiki as wiki_service
    user = _user(db, principal, tenant_id)
    ids = list(body.knowledge_base_ids)
    if body.knowledge_base_id is not None:
        ids.append(body.knowledge_base_id)
    return {'success': True, 'data': wiki_service.search_pages_across(
        db, tenant_id, user.id, ids, body.query, body.limit)}


@router.post('/wiki-search')
def wiki_search_across(tenant_id: UUID, body: WikiSearchInput,
                       principal: Principal = Depends(get_principal),
                       db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Cross-base wiki search over readable wiki bases (tenant-prefixed compatibility route)."""
    return _wiki_search(tenant_id, body, principal, db)


@global_router.post('/wiki-search')
def global_wiki_search_across(body: WikiSearchInput,
                              tenant_id: UUID | None = Depends(get_tenant_header),
                              principal: Principal = Depends(get_principal),
                              db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """WeKnora ``POST /api/v1/wiki-search``; the current space comes from ``X-Tenant-ID``."""
    if tenant_id is None:
        raise HTTPException(status_code=404, detail='No current space was selected')
    return _wiki_search(tenant_id, body, principal, db)


# ---------------------------------------------------------------- moves and copies

@router.get('/bases/{kb_id}/move-targets')
def list_move_targets(tenant_id: UUID, kb_id: UUID, principal: Principal = Depends(get_principal),
                      db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    rows = service.move_targets(db, tenant_id, user.id, kb_id)
    return {'items': [service.base_view(db, kb, tenant_id, user.id) for kb in rows]}


class MoveInput(BaseModel):
    knowledge_ids: list[UUID] = Field(min_length=1, max_length=20)
    source_kb_id: UUID
    target_kb_id: UUID
    mode: Literal['reuse_vectors', 'reparse']


@router.post('/move')
async def move_knowledge(tenant_id: UUID, body: MoveInput, principal: Principal = Depends(get_principal),
                         db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Move up to 20 completed documents; the response carries the WeKnora task id for polling."""
    with db.begin():
        user = _user(db, principal, tenant_id)
        task, stale_versions = service.move_documents(
            db, tenant_id, user.id, source_kb_id=body.source_kb_id, target_kb_id=body.target_kb_id,
            knowledge_ids=body.knowledge_ids, mode=body.mode)
        task_id = task.id
    if stale_versions:
        try:
            source = db.get(KnowledgeBaseRecord, body.source_kb_id)
            if source is not None:
                from nexus_knowledge.index import collection_name
                index = stores.vector_index_for(db, source)
                try:
                    await index.delete_versions(collection_name(str(source.id)), stale_versions)
                finally:
                    await index.close()
        except Exception:  # stale rows are invisible to the target; cleanup is best effort
            logger.warning('Could not remove moved versions from the source index', exc_info=True)
    return {'task_id': str(task_id), 'source_kb_id': str(body.source_kb_id),
            'target_kb_id': str(body.target_kb_id), 'knowledge_count': len(set(body.knowledge_ids)),
            'message': 'Knowledge move task started'}


@router.get('/move/progress/{task_id}')
def get_move_progress(tenant_id: UUID, task_id: UUID, principal: Principal = Depends(get_principal),
                      db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    return service.transfer_progress(db, tenant_id, user.id, task_id)


class CopyInput(BaseModel):
    """WeKnora ``POST /knowledge-bases/copy`` body."""

    task_id: str | None = Field(None, max_length=128)
    source_id: UUID
    target_id: UUID | None = None


@router.post('/copy')
async def copy_knowledge_base(tenant_id: UUID, body: CopyInput,
                              principal: Principal = Depends(get_principal),
                              db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Clone a base (documents, chunks, FAQ and tags) into a new or empty target base."""
    task_id = UUID(body.task_id) if body.task_id else None
    with db.begin():
        user = _user(db, principal, tenant_id)
        task, source, target, pairs, version_ids = service.prepare_copy(
            db, tenant_id, user.id, source_kb_id=body.source_id, target_kb_id=body.target_id, task_id=task_id)
        copied_task_id, source_id, target_id = task.id, source.id, target.id
        source_store = stores.blob_store_for(db, source)
        target_store = stores.blob_store_for(db, target)
    try:
        for source_key, target_key in pairs:
            await target_store.put(target_key, await source_store.get(source_key))
        with db.begin():
            service.finish_copy(db, copied_task_id, version_ids)
    except Exception as exc:
        with db.begin():
            service.fail_copy(db, copied_task_id, str(exc))
        raise
    return {'success': True, 'data': {
        'task_id': str(copied_task_id), 'source_id': str(source_id), 'target_id': str(target_id),
        'message': 'Knowledge base copy task started'}}


@router.get('/copy/progress/{task_id}')
def get_copy_progress(tenant_id: UUID, task_id: UUID, principal: Principal = Depends(get_principal),
                      db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    return {'success': True, 'data': service.transfer_progress(db, tenant_id, user.id, task_id)}


# ---------------------------------------------------------------- sharing and activity

class ShareInput(BaseModel):
    shared_space_id: UUID
    level: Literal['viewer', 'editor', 'admin'] = 'viewer'


@router.get('/bases/{kb_id}/shares')
def list_shares(tenant_id: UUID, kb_id: UUID, principal: Principal = Depends(get_principal),
                db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Shared spaces the base is shared into (owning space's owner or admin)."""
    return {'items': kb_shares.list_base_shares(db, principal, tenant_id, kb_id)}


@router.post('/bases/{kb_id}/shares', status_code=201)
def share_base(tenant_id: UUID, kb_id: UUID, body: ShareInput, principal: Principal = Depends(get_principal),
               db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Share a base of this space into a shared space; sharing again changes the level."""
    return kb_shares.share_base(db, principal, tenant_id, kb_id, body.shared_space_id, body.level)


@router.delete('/bases/{kb_id}/shares/{shared_space_id}', status_code=204)
def unshare_base(tenant_id: UUID, kb_id: UUID, shared_space_id: UUID, principal: Principal = Depends(get_principal),
                 db: Session = Depends(get_database_session)) -> Response:
    kb_shares.unshare_base(db, principal, tenant_id, kb_id, shared_space_id)
    return Response(status_code=204)


@router.get('/shared-bases')
def list_shared_bases(tenant_id: UUID, principal: Principal = Depends(get_principal),
                      db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Bases of other spaces readable here through a shared space, with the effective level."""
    user = _user(db, principal, tenant_id)
    levels = kb_shares.shared_levels(db, tenant_id, user.id)
    items = []
    for kb in access.readable_bases(db, tenant_id, user.id, list(levels) or None) if levels else []:
        if kb.tenant_id == tenant_id or kb.id not in levels:
            continue
        owner = db.get(TenantRecord, kb.tenant_id)
        items.append({**service.base_view(db, kb, tenant_id, user.id), 'level': levels[kb.id],
                      'owner_tenant_id': str(kb.tenant_id), 'owner_tenant_name': owner.name if owner else ''})
    return {'items': items}


@router.get('/bases/{kb_id}/activity')
def list_activity(tenant_id: UUID, kb_id: UUID, limit: int = Query(50, ge=1, le=200),
                  principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Audit records of the base and its documents, newest first (WeKnora activity log)."""
    user = _user(db, principal, tenant_id)
    kb = access.readable_base(db, kb_id, tenant_id, user.id)
    doc_ids = [str(i) for i in db.scalars(select(KnowledgeDocumentRecord.id).where(
        KnowledgeDocumentRecord.kb_id == kb.id))]
    rows = db.scalars(select(AuditRecord).where(AuditRecord.tenant_id == kb.tenant_id, or_(
        (AuditRecord.target_type == access.KIND) & (AuditRecord.target_id == str(kb.id)),
        (AuditRecord.target_type == 'knowledge_document') & AuditRecord.target_id.in_(doc_ids or ['-'])))
        .order_by(AuditRecord.created_at.desc()).limit(limit)).all()
    return {'items': [{'id': str(r.id), 'action': r.action, 'target_type': r.target_type, 'target_id': r.target_id,
                       'actor_user_id': str(r.actor_user_id), 'result': r.result, 'metadata': r.metadata_json,
                       'created_at': r.created_at.isoformat()} for r in rows]}


# ---------------------------------------------------------------- vector stores and storage backends

class VectorStoreInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    engine: str = Field(min_length=1, max_length=32)
    connection_config: dict[str, Any] = Field(default_factory=dict)
    index_config: dict[str, Any] = Field(default_factory=dict)


class VectorStoreUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=160)


class VectorStoreTestInput(BaseModel):
    """Unsaved connection probe; no name and no persistence (WeKnora ``test/raw``)."""

    engine: str = Field(min_length=1, max_length=32)
    connection_config: dict[str, Any] = Field(default_factory=dict)
    index_config: dict[str, Any] = Field(default_factory=dict)


class StorageBackendInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    provider: str = Field(min_length=1, max_length=32)
    config: dict[str, Any] = Field(default_factory=dict)


class StorageBackendUpdate(BaseModel):
    """Only the name is mutable; the provider and directory are fixed after creation."""

    name: str = Field(min_length=1, max_length=160)


class StorageBackendTestInput(BaseModel):
    """Unsaved storage probe; the server checks the deployment policy and never persists it."""

    provider: str = Field(min_length=1, max_length=32)
    config: dict[str, Any] = Field(default_factory=dict)


@router.get('/vector-store-types')
def list_vector_store_types(tenant_id: UUID, principal: Principal = Depends(get_principal),
                            db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Every cataloged vector engine with its form fields, ``status`` and ``verified`` (planned: no fields)."""
    from nexus_knowledge.index.schemas import CONNECTION_FIELDS, INDEX_FIELDS
    _user(db, principal, tenant_id)
    items = []
    for row in capabilities.snapshot():
        if row['group'] != 'vector_engine':
            continue
        available = row['status'] == 'available'
        items.append({'type': row['key'], 'display_name': row['label'], 'status': row['status'],
                      'stage': row['stage'], 'verified': row['verified'],
                      'connection_fields': CONNECTION_FIELDS.get(row['key'], []) if available else [],
                      'index_fields': INDEX_FIELDS.get(row['key'], []) if available else []})
    return {'items': items}


@router.get('/vector-stores')
def list_vector_stores(tenant_id: UUID, principal: Principal = Depends(get_principal),
                       db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    return {'items': stores.list_vector_stores(db, tenant_id, user.id)}


@router.post('/vector-stores', status_code=201)
async def create_vector_store(tenant_id: UUID, body: VectorStoreInput, principal: Principal = Depends(get_principal),
                              db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Create a store only after the configuration actually answers a connection probe."""
    with db.begin():
        user = _user(db, principal, tenant_id)
        stores.precheck_vector_store(db, tenant_id, user.id, name=body.name, engine=body.engine,
                                     connection_config=body.connection_config, index_config=body.index_config)
        user_id = user.id
    probe = await _probe(body.engine, body.connection_config, body.index_config)
    if not probe.get('ok'):
        raise InvalidConfiguration(str(probe.get('message') or 'vector store connection test failed'))
    with db.begin():
        row = stores.create_vector_store(db, tenant_id, user_id, name=body.name, engine=body.engine,
                                         connection_config=body.connection_config, index_config=body.index_config)
    return stores.vector_store_view(row)


@router.put('/vector-stores/{store_id}')
def update_vector_store(tenant_id: UUID, store_id: UUID, body: VectorStoreUpdate,
                        principal: Principal = Depends(get_principal),
                        db: Session = Depends(get_database_session)) -> dict[str, Any]:
    with db.begin():
        user = _user(db, principal, tenant_id)
        row = stores.update_vector_store(db, tenant_id, user.id, store_id, name=body.name)
    return stores.vector_store_view(row)


@router.delete('/vector-stores/{store_id}', status_code=204)
def delete_vector_store(tenant_id: UUID, store_id: UUID, principal: Principal = Depends(get_principal),
                        db: Session = Depends(get_database_session)) -> Response:
    with db.begin():
        user = _user(db, principal, tenant_id)
        stores.delete_vector_store(db, tenant_id, user.id, store_id)
    return Response(status_code=204)


@router.post('/vector-stores/{store_id}/test')
async def test_vector_store(tenant_id: UUID, store_id: str, principal: Principal = Depends(get_principal),
                            db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Connection test of a registered store (``builtin`` for the builtin SQLite store)."""
    user = _user(db, principal, tenant_id)
    row = stores.vector_store_of_tenant(db, tenant_id, store_id)
    if row is None:
        return await _ping(stores.builtin_vector_index())
    return await _probe(row.engine, stores.reveal_config(row.id, row.connection_config), row.index_config)


@router.post('/vector-stores/test')
async def test_vector_store_draft(tenant_id: UUID, body: VectorStoreTestInput,
                                  principal: Principal = Depends(get_principal),
                                  db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Connection test of an unsaved configuration (space admins); nothing is stored."""
    from nexus_platform.tenants.service import ADMIN_ROLES
    user = resolve_user(db, principal)
    require_membership(db, tenant_id, user.id, roles=ADMIN_ROLES)
    capabilities.require_available('vector_engine', body.engine)
    from nexus_platform.knowledge.connections import check_store
    check_store('vector', body.engine, body.connection_config)
    return await _probe(body.engine, body.connection_config, body.index_config)


async def _probe(engine: str, connection_config: dict[str, Any], index_config: dict[str, Any]) -> dict[str, Any]:
    """Open and ping an index, mapping configuration failures to a stable, secret-free result."""
    try:
        index = _engines.open_index(engine, connection_config, index_config)
    except _engines.VectorStoreError as exc:
        return {'ok': False, 'code': exc.code, 'message': str(exc)[:300]}
    except (ValueError, TypeError):
        return {'ok': False, 'code': 'invalid_config', 'message': 'Invalid vector store configuration'}
    except OSError as exc:
        return {'ok': False, 'code': 'connection_failed', 'message': type(exc).__name__}
    return await _ping(index)


async def _ping(index) -> dict[str, Any]:
    try:
        return {'ok': True, 'details': await index.ping()}
    except _engines.VectorStoreError as exc:
        return {'ok': False, 'code': exc.code, 'message': str(exc)[:300]}
    except OSError as exc:
        return {'ok': False, 'code': 'connection_failed', 'message': type(exc).__name__}
    finally:
        await index.close()


@router.get('/storage-backend-types')
def list_storage_backend_types(tenant_id: UUID, principal: Principal = Depends(get_principal),
                               db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """WeKnora provider catalog with dynamic field metadata for the settings page."""
    from nexus_knowledge.providers import STORAGE_DISPLAY_NAMES, STORAGE_FIELDS, STORAGE_PROVIDERS
    _user(db, principal, tenant_id)
    rows = {row['key']: row for row in capabilities.snapshot() if row['group'] == 'storage_provider'}
    items = []
    for provider in STORAGE_PROVIDERS:
        row = rows.get(provider)
        if row is None or row['status'] != 'available':
            continue
        items.append({'type': provider, 'display_name': STORAGE_DISPLAY_NAMES[provider],
                      'status': row['status'], 'stage': row['stage'], 'verified': row['verified'],
                      'fields': STORAGE_FIELDS[provider]})
    return {'items': items}


@router.get('/storage-backends')
def list_storage_backends(tenant_id: UUID, principal: Principal = Depends(get_principal),
                          db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    return {'items': stores.list_storage_backends(db, tenant_id, user.id)}


@router.post('/storage-backends', status_code=201)
async def create_storage_backend(tenant_id: UUID, body: StorageBackendInput, principal: Principal = Depends(get_principal),
                                 db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Create a store only after its provider actually answers a connection probe."""
    with db.begin():
        user = _user(db, principal, tenant_id)
        name, provider, config = stores.precheck_storage_backend(
            db, tenant_id, user.id, name=body.name, provider=body.provider, config=body.config)
        user_id = user.id
    probe = await _storage_probe(provider, config)
    if not probe.get('ok'):
        raise InvalidConfiguration(str(probe.get('message') or 'storage connection test failed'))
    with db.begin():
        row = stores.create_storage_backend(db, tenant_id, user_id, name=name, provider=provider, config=config)
    return stores.storage_backend_view(row)


@router.put('/storage-backends/{backend_id}')
def update_storage_backend(tenant_id: UUID, backend_id: UUID, body: StorageBackendUpdate,
                           principal: Principal = Depends(get_principal),
                           db: Session = Depends(get_database_session)) -> dict[str, Any]:
    with db.begin():
        user = _user(db, principal, tenant_id)
        row = stores.update_storage_backend(db, tenant_id, user.id, backend_id, name=body.name)
    return stores.storage_backend_view(row)


@router.delete('/storage-backends/{backend_id}', status_code=204)
def delete_storage_backend(tenant_id: UUID, backend_id: UUID, principal: Principal = Depends(get_principal),
                           db: Session = Depends(get_database_session)) -> Response:
    with db.begin():
        user = _user(db, principal, tenant_id)
        stores.delete_storage_backend(db, tenant_id, user.id, backend_id)
    return Response(status_code=204)


async def _storage_ping(blob) -> dict[str, Any]:
    """Map an opened storage backend's probe to a stable, secret-free result."""
    from nexus_knowledge.providers import BlobStoreError
    try:
        return {'ok': True, 'details': await blob.ping()}
    except BlobStoreError as exc:
        return {'ok': False, 'code': exc.code, 'message': str(exc)[:300]}
    except OSError as exc:
        return {'ok': False, 'code': 'io_error', 'message': type(exc).__name__}
    except Exception as exc:
        return {'ok': False, 'code': 'provider_error', 'message': type(exc).__name__}


async def _storage_probe(provider: str, config: dict[str, Any]) -> dict[str, Any]:
    from nexus_knowledge.providers import BlobStoreError
    from nexus_platform.knowledge.connections import check_store
    try:
        check_store('storage', provider, config)
        blob = stores.open_storage_backend(provider, config)
    except BlobStoreError as exc:
        return {'ok': False, 'code': exc.code, 'message': str(exc)[:300]}
    except InvalidConfiguration as exc:
        return {'ok': False, 'code': exc.code, 'message': str(exc)[:300]}
    except (ValueError, TypeError):
        return {'ok': False, 'code': 'invalid_config', 'message': 'Invalid storage configuration'}
    except OSError as exc:
        return {'ok': False, 'code': 'connection_failed', 'message': type(exc).__name__}
    except Exception as exc:
        return {'ok': False, 'code': 'provider_error', 'message': type(exc).__name__}
    return await _storage_ping(blob)


@router.post('/storage-backends/test')
async def test_storage_backend_draft(tenant_id: UUID, body: StorageBackendTestInput,
                                     principal: Principal = Depends(get_principal),
                                     db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Probe an unsaved storage configuration (space admins); nothing is stored."""
    from nexus_knowledge.providers import BlobStoreError, normalize_provider, validate_storage_config
    from nexus_platform.knowledge.connections import check_store
    user = resolve_user(db, principal)
    require_membership(db, tenant_id, user.id, roles=ADMIN_ROLES)
    try:
        provider = normalize_provider(body.provider)
        capabilities.require_available('storage_provider', provider)
        config = validate_storage_config(provider, body.config)
        check_store('storage', provider, config)
    except BlobStoreError as exc:
        return {'ok': False, 'code': exc.code, 'message': str(exc)[:300]}
    except InvalidConfiguration as exc:
        return {'ok': False, 'code': exc.code, 'message': str(exc)[:300]}
    return await _storage_probe(provider, config)


@router.post('/storage-backends/{backend_id}/test')
async def test_storage_backend(tenant_id: UUID, backend_id: str, principal: Principal = Depends(get_principal),
                               db: Session = Depends(get_database_session)) -> dict[str, Any]:
    user = _user(db, principal, tenant_id)
    row = stores.storage_backend_of_tenant(db, tenant_id, backend_id)
    if row is None:
        return await _storage_ping(stores.builtin_blob_store())
    return await _storage_probe(row.provider, stores.reveal_config(row.id, row.config))

"""Knowledge bases and documents (openspec 2026-11-06-knowledge-base K1.4).

Every function runs inside the caller's transaction (``with db.begin():`` in the API layer) and checks access
with :mod:`.access`. Blob writes happen before the database rows are committed: a failed commit leaves an
orphan file under an unused key (harmless, removed by cleanup), never a row pointing at a missing file.

Lifecycle summary:
- upload: SHA-256 of the bytes; the same hash already present in the target folder returns that document
  (``deduplicated``). Otherwise the file is stored, a new document (or a new version of the document with
  the same filename) is created as ``pending`` and an ``index`` job is queued. The previous version stays
  current and searchable until the new one is ``ready``.
- delete: the document or base is marked ``deleting`` (invisible to every search at once) and a ``cleanup``
  job removes index rows, chunks, versions and files.
"""
from __future__ import annotations

import hashlib
import mimetypes
from typing import Any, Sequence
from uuid import UUID

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from nexus_core.platform import new_id, utc_now
from nexus_knowledge import capabilities
from nexus_knowledge.ingest.chunk import ChunkConfig
from nexus_knowledge.ingest import anydoc
from nexus_knowledge.ingest.parse import SUPPORTED_SUFFIXES, suffix_of
from nexus_platform.authz.audit import audit
from nexus_platform.authz.resources import register_resource, deactivate_resource
from nexus_platform.errors import Conflict, Forbidden, NotFound
from nexus_platform.authz.permissions import require_api_permission
from nexus_platform.identity.service import require_membership
from nexus_platform.persistence.models import (FaqEntryRecord, KnowledgeBaseRecord, KnowledgeBaseShareRecord,
                                               KnowledgeChunkRecord, KnowledgeDocumentRecord,
                                               KnowledgeDocumentVersionRecord, KnowledgeJobRecord, KnowledgeTagRecord,
                                               KnowledgeTransferTaskRecord, UserRecord)
from . import access, media, organize, stores
from .hashing import text_hash
from nexus_knowledge.retrieval import synonyms as synonym_rules
from .graph import config as graph_config
from . import faq as faq_rules
from . import parsers  # noqa: F401  (registers the external parser engines in the catalog)
from . import rerank as rerank_rules

KB_TYPES = ('document', 'faq', 'wiki')
INDEXING_KEYS = ('vector', 'keyword', 'graph', 'wiki')
DEFAULT_INDEXING = {'vector': True, 'keyword': True, 'graph': False, 'wiki': False}


# ---------------------------------------------------------------- views

def base_view(db: Session, kb: KnowledgeBaseRecord, tenant_id: UUID, user_id: UUID) -> dict[str, Any]:
    counts = db.execute(select(func.count(KnowledgeDocumentRecord.id)).where(
        KnowledgeDocumentRecord.kb_id == kb.id, KnowledgeDocumentRecord.status == 'active')).scalar_one()
    if kb.kb_type == 'faq':  # entries are the "documents" of a FAQ base
        from nexus_platform.persistence.models import FaqEntryRecord
        counts = db.execute(select(func.count(FaqEntryRecord.id)).where(
            FaqEntryRecord.kb_id == kb.id, FaqEntryRecord.status == 'active')).scalar_one()
    processing = db.execute(select(func.count(KnowledgeDocumentVersionRecord.id)).where(
        KnowledgeDocumentVersionRecord.kb_id == kb.id,
        KnowledgeDocumentVersionRecord.state.in_(('pending', 'parsed', 'embedded')))).scalar_one()
    chunks = db.execute(select(func.count(KnowledgeChunkRecord.id)).join(
        KnowledgeDocumentRecord, KnowledgeDocumentRecord.current_version_id == KnowledgeChunkRecord.version_id).where(
        KnowledgeDocumentRecord.kb_id == kb.id, KnowledgeDocumentRecord.status == 'active',
        KnowledgeChunkRecord.parent_id.is_(None))).scalar_one()
    creator = db.get(UserRecord, kb.created_by)
    return {
        'id': str(kb.id), 'tenant_id': str(kb.tenant_id), 'name': kb.name, 'description': kb.description,
        'type': kb.kb_type, 'indexing_strategy': {key: bool(kb.indexing.get(key)) for key in INDEXING_KEYS},
        'vector_store_id': str(kb.vector_store_id) if kb.vector_store_id else stores.BUILTIN,
        'vector_engine': stores.engine_of(db, kb),
        'storage_backend_id': str(kb.storage_backend_id) if kb.storage_backend_id else stores.BUILTIN,
        'embedding_model_id': str(kb.embedding_model_id) if kb.embedding_model_id else None,
        'embedding_dimension': kb.embedding_dimension,
        'chunking_config': {'chunk_size': kb.chunk_size, 'chunk_overlap': kb.chunk_overlap},
        'settings': dict(kb.settings), 'shared': kb.tenant_id != tenant_id,
        'ownership': kb.ownership, 'visibility': kb.visibility, 'owned_by_me': kb.created_by == user_id,
        # can_edit keeps the copied WeKnora pages working: it gates content editing, which maintainers may do.
        'can_edit': kb.tenant_id == tenant_id and access.can_maintain(db, kb, user_id),
        'can_maintain': kb.tenant_id == tenant_id and access.can_maintain(db, kb, user_id),
        'can_manage': kb.tenant_id == tenant_id and access.can_manage(db, kb, user_id),
        'can_govern': kb.tenant_id == tenant_id and access.can_govern(db, kb, user_id),
        'knowledge_count': counts, 'chunk_count': chunks, 'processing_count': processing,
        'is_processing': processing > 0, 'creator_id': str(kb.created_by),
        'creator_name': getattr(creator, 'display_name', None) or '',
        'is_pinned': bool(kb.pinned), 'pinned_at': kb.pinned_at.isoformat() if kb.pinned_at else None,
        'created_at': kb.created_at.isoformat(), 'updated_at': kb.updated_at.isoformat(),
    }


def version_view(version: KnowledgeDocumentVersionRecord) -> dict[str, Any]:
    return {'id': str(version.id), 'version': version.version, 'state': version.state, 'size': version.size,
            'mime': version.mime, 'content_hash': version.content_hash, 'chunk_count': version.chunk_count,
            'indexed_count': version.indexed_count, 'error_code': version.error_code,
            'error_message': version.error_message, 'created_at': version.created_at.isoformat(),
            'updated_at': version.updated_at.isoformat()}


def document_view(db: Session, doc: KnowledgeDocumentRecord) -> dict[str, Any]:
    latest = db.get(KnowledgeDocumentVersionRecord, doc.latest_version_id) if doc.latest_version_id else None
    current = db.get(KnowledgeDocumentVersionRecord, doc.current_version_id) if doc.current_version_id else None
    summary = current.summary if current and current.summary else None
    return {'id': str(doc.id), 'kb_id': str(doc.kb_id), 'filename': doc.filename, 'title': doc.filename,
            'status': doc.status, 'source_type': doc.source_type,
            'current_version': version_view(current) if current else None,
            'latest_version': version_view(latest) if latest else None,
            'parse_status': _parse_status(latest), 'file_type': suffix_of(doc.filename).lstrip('.'),
            'summary': summary, 'description': summary,
            'summary_status': _summary_status(current),
            'tag_ids': list(doc.tag_ids or []), 'folder_path': doc.folder_path or '',
            'custom_metadata': dict(doc.custom_metadata or {}),
            'created_at': doc.created_at.isoformat(), 'updated_at': doc.updated_at.isoformat()}


def _parse_status(version: KnowledgeDocumentVersionRecord | None) -> str:
    """WeKnora's ``parse_status`` vocabulary for the copied document list."""
    if version is None:
        return 'pending'
    return {'draft': 'pending', 'pending': 'pending', 'parsed': 'processing', 'embedded': 'processing',
            'ready': 'completed', 'failed': 'failed', 'cancelled': 'cancelled',
            'superseded': 'completed'}[version.state]


def _summary_status(version: KnowledgeDocumentVersionRecord | None) -> str:
    if version is None:
        return 'none'
    step = (version.enrichment or {}).get('summary')
    if step in ('pending', 'processing'):
        return step
    if version.summary:
        return 'completed'
    return step or 'none'


# ---------------------------------------------------------------- knowledge bases

def _check_settings(db: Session, tenant_id: UUID, *, kb_type: str, indexing: dict[str, Any],
                    vector_store_id: str | None, storage_backend_id: str | None,
                    embedding_model_id: UUID | None, chunk_size: int, chunk_overlap: int,
                    settings: dict[str, Any] | None = None, user_id: UUID | None = None):
    if kb_type not in KB_TYPES:
        raise ValueError(f'type must be one of {", ".join(KB_TYPES)}')
    capabilities.require_available('kb_type', kb_type)
    normalized = {key: bool(indexing.get(key, DEFAULT_INDEXING[key])) for key in INDEXING_KEYS}
    if kb_type == 'wiki':
        normalized['wiki'] = True  # a wiki base always synthesizes pages
    for key, enabled in normalized.items():
        if enabled:
            capabilities.require_available('indexing', key)
    if not any(normalized.values()):
        raise ValueError('enable at least one indexing strategy (RAG, wiki or graph)')
    if kb_type == 'faq':
        if normalized['graph'] or normalized['wiki']:
            raise ValueError('FAQ knowledge bases index questions and answers only (no graph or wiki)')
        faq_rules.validate_config(settings)
    image_config = (settings or {}).get('image_processing_config')
    if isinstance(image_config, dict) and image_config:
        from nexus_knowledge.images import validate_image_pipeline
        pipeline_id = image_config.get('image_pipeline') or (
            'smartocr' if image_config.get('image_attrs_enabled') else 'default')
        violations = validate_image_pipeline(str(pipeline_id), image_config.get('image_pipeline_params') or {})
        if violations:
            raise ValueError(violations[0]['message_key'])
    if normalized['wiki']:
        # Synthesis calls a chat model with the creator's key (decision 6).
        raw = (settings or {}).get('wiki_config') or {}
        try:
            model = UUID(str(raw.get('synthesis_model_id'))) if raw.get('synthesis_model_id') else None
        except ValueError:
            model = None
        if model is None:
            raise ValueError('a wiki needs a synthesis model (wiki_config.synthesis_model_id)')
        if user_id is not None:
            _authorize_chat_model(db, tenant_id, user_id, model)
    microsoft_graph = False
    if normalized['graph']:
        # Graph building calls a chat model with the creator's key (decision 6) and needs a valid configuration.
        config = graph_config.parse(settings)
        microsoft_graph = config.mode == graph_config.MODE
        if microsoft_graph:
            if kb_type != 'document' or any(normalized[key] for key in ('vector', 'keyword', 'wiki')):
                raise ValueError('Microsoft GraphRAG requires document type and is exclusive with RAG and Wiki')
            if embedding_model_id is None:
                raise ValueError('Microsoft GraphRAG needs an embedding model')
        if config.store != 'builtin':
            from nexus_platform.persistence.models import GraphStoreRecord
            try:
                row = db.get(GraphStoreRecord, UUID(config.store))
            except ValueError:
                row = None
            if row is None or row.tenant_id != tenant_id:
                raise NotFound('Graph store not found')
        if user_id is not None:
            _authorize_chat_model(db, tenant_id, user_id, config.model_id)
    ChunkConfig.from_settings(chunk_size, chunk_overlap, (settings or {}).get('chunking_config'))
    synonym_rules.parse((settings or {}).get('synonyms'))  # rejects malformed synonym groups
    _check_enrichment(db, tenant_id, user_id, settings)
    rerank_rules.validate(settings)
    rerank_block = (settings or {}).get('rerank_config') or {}
    if rerank_block.get('enabled') and user_id is not None:
        _authorize_model_of_type(db, tenant_id, user_id, UUID(str(rerank_block['model_id'])), 'rerank')
    for rule in ((settings or {}).get('chunking_config') or {}).get('parser_engine_rules') or []:
        if isinstance(rule, dict) and rule.get('engine'):
            capabilities.require_available('parser_engine', str(rule['engine']))  # external engines are planned
    store = stores.vector_store_of_tenant(db, tenant_id, vector_store_id)
    backend = stores.storage_backend_of_tenant(db, tenant_id, storage_backend_id)
    if normalized['vector'] and embedding_model_id is None:
        raise ValueError('vector indexing needs an embedding model')
    engine = store.engine if store else 'sqlite'
    from nexus_knowledge.index import FACTORIES
    factory = FACTORIES.get(engine)
    if getattr(factory, 'requires_vectors', False) and not (normalized['vector'] or microsoft_graph):
        raise ValueError(f'{engine} stores need vector indexing with an embedding model')
    return normalized, store, backend


def create_base(db: Session, tenant_id: UUID, user_id: UUID, *, name: str, description: str = '',
                kb_type: str = 'document', indexing: dict[str, Any] | None = None, vector_store_id: str | None = None,
                storage_backend_id: str | None = None, embedding_model_id: UUID | None = None,
                chunk_size: int = 800, chunk_overlap: int = 120, settings: dict[str, Any] | None = None,
                ownership: str = access.PERSONAL, visibility: str | None = None) -> KnowledgeBaseRecord:
    """Create a base. ``ownership`` comes from the entry point, never from the request body: the workspace creates
    ``personal`` bases, the enterprise admin API creates ``enterprise`` bases (needs ``enterprise_kbs:manage``)."""
    if ownership not in access.OWNERSHIPS:
        raise ValueError('Unknown knowledge base ownership')
    # Personal bases start private, enterprise bases start visible to every member (decision 3).
    visibility = visibility or (access.PRIVATE if ownership == access.PERSONAL else access.TENANT)
    if visibility not in access.VISIBILITIES:
        raise ValueError('visibility must be private or tenant')
    require_membership(db, tenant_id, user_id)
    if ownership == access.ENTERPRISE:
        require_api_permission(db, tenant_id, user_id, access.MANAGE_ENTERPRISE_KBS)
    name = (name or '').strip()
    if not name or len(name) > 160:
        raise ValueError('name must be 1-160 characters')
    normalized, store, backend = _check_settings(
        db, tenant_id, kb_type=kb_type, indexing=indexing or {}, vector_store_id=vector_store_id,
        storage_backend_id=storage_backend_id, embedding_model_id=embedding_model_id, chunk_size=chunk_size,
        chunk_overlap=chunk_overlap, settings=settings, user_id=user_id)
    if embedding_model_id is not None:
        _authorize_embedding(db, tenant_id, user_id, embedding_model_id)
    _unique_name(db, tenant_id, name)
    now = utc_now()
    kb = KnowledgeBaseRecord(
        id=new_id(), tenant_id=tenant_id, name=name, description=(description or '')[:2000], kb_type=kb_type,
        ownership=ownership, visibility=visibility, indexing=normalized, vector_store_id=store.id if store else None,
        storage_backend_id=backend.id if backend else None, embedding_model_id=embedding_model_id,
        chunk_size=chunk_size, chunk_overlap=chunk_overlap, settings=dict(settings or {}), status='active',
        created_by=user_id, created_at=now, updated_at=now)
    db.add(kb)
    db.flush()
    register_resource(db, tenant_id=tenant_id, kind=access.KIND, resource_id=str(kb.id), version_id=None)
    audit(db, tenant_id, user_id, 'knowledge_base.created', access.KIND, str(kb.id),
          {'type': kb_type, 'engine': store.engine if store else 'sqlite', 'ownership': ownership})
    return kb


def _unique_name(db: Session, tenant_id: UUID, name: str, exclude: UUID | None = None) -> None:
    query = select(KnowledgeBaseRecord.id).where(KnowledgeBaseRecord.tenant_id == tenant_id,
                                                 KnowledgeBaseRecord.name == name,
                                                 KnowledgeBaseRecord.status == 'active')
    if exclude is not None:
        query = query.where(KnowledgeBaseRecord.id != exclude)
    if db.scalar(query) is not None:
        raise Conflict('A knowledge base with this name already exists')


def _check_enrichment(db: Session, tenant_id: UUID, user_id: UUID | None, settings: dict[str, Any] | None) -> None:
    """Models named for summaries, question generation, auto-tagging and the profile must be chat models the
    creator may use (they run with the creator's key), and counts must be in range."""
    settings = settings or {}
    config = settings.get('question_generation_config') or {}
    if config.get('enabled') and not 1 <= int(config.get('question_count', 3)) <= 10:
        raise ValueError('question_count must be between 1 and 10')
    tag_config = settings.get('auto_tag_config') or {}
    if tag_config.get('enabled') and not 1 <= int(tag_config.get('max_tags', 3)) <= 10:
        raise ValueError('max_tags must be between 1 and 10')
    if user_id is None:
        return
    for key, model_type in (('vlm_config', 'vision'), ('asr_config', 'speech')):
        block = settings.get(key) or {}
        if block.get('enabled'):
            if not block.get('model_id'):
                raise ValueError(f'{key} needs a {model_type} model (model_id)')
            _authorize_model_of_type(db, tenant_id, user_id, UUID(str(block['model_id'])), model_type)
    wanted = {settings.get('summary_model_id'), config.get('model_id'), tag_config.get('model_id'),
              (settings.get('profile_config') or {}).get('model_id')}
    for value in wanted:
        if value:
            try:
                _authorize_chat_model(db, tenant_id, user_id, UUID(str(value)))
            except ValueError as exc:
                raise ValueError(f'invalid model for knowledge enrichment: {exc}') from None


def _authorize_model_of_type(db: Session, tenant_id: UUID, user_id: UUID, model_profile_id: UUID, model_type: str) -> None:
    from nexus_platform.models.provider_settings import authorize_model

    profile = authorize_model(db, tenant_id, user_id, model_profile_id)
    if profile.model_type != model_type:
        raise ValueError(f'the model must be a {model_type} model')


def _authorize_chat_model(db: Session, tenant_id: UUID, user_id: UUID, model_profile_id: UUID) -> None:
    _authorize_model_of_type(db, tenant_id, user_id, model_profile_id, 'chat')


def _authorize_embedding(db: Session, tenant_id: UUID, user_id: UUID, model_profile_id: UUID) -> None:
    """The creator must be able to use the embedding model: indexing runs with the creator's key (decision 6)."""
    from nexus_platform.models.provider_settings import authorize_model

    profile = authorize_model(db, tenant_id, user_id, model_profile_id)
    if profile.model_type != 'embedding':
        raise ValueError('embedding_model_id must be an embedding model')


def update_base(db: Session, tenant_id: UUID, user_id: UUID, kb_id: UUID, changes: dict[str, Any]
                ) -> KnowledgeBaseRecord:
    """Change name, description, visibility, settings and chunking; the vector store and storage backend are fixed.

    Making a base private is refused (``kb_in_use``) while agents that other members may use bind it, or while it
    is shared into a shared space.

    Changing the embedding model or chunking does not rebuild existing documents by itself; ``rebuild_base``
    re-indexes every document (a full rebuild also resets the embedding dimension).
    """
    kb = access.manageable_base(db, kb_id, tenant_id, user_id)
    if 'name' in changes:
        name = (changes['name'] or '').strip()
        if not name or len(name) > 160:
            raise ValueError('name must be 1-160 characters')
        _unique_name(db, tenant_id, name, exclude=kb.id)
        kb.name = name
    if 'description' in changes:
        kb.description = (changes['description'] or '')[:2000]
    if 'visibility' in changes and changes['visibility'] != kb.visibility:
        if changes['visibility'] not in access.VISIBILITIES:
            raise ValueError('visibility must be private or tenant')
        if changes['visibility'] != access.TENANT and db.scalar(select(func.count()).select_from(
                KnowledgeBaseShareRecord).where(KnowledgeBaseShareRecord.kb_id == kb.id)):
            raise Conflict('kb_in_use: remove the shares to shared spaces first')
        audit(db, tenant_id, user_id, 'knowledge_base.visibility_changed', access.KIND, str(kb.id),
              {'from': kb.visibility, 'to': changes['visibility']})
        kb.visibility = changes['visibility']
        recheck_agents(db, kb)
    if 'vector_store_id' in changes and (changes['vector_store_id'] or stores.BUILTIN) != (
            str(kb.vector_store_id) if kb.vector_store_id else stores.BUILTIN):
        raise Conflict('The vector store of a knowledge base cannot change')
    if 'storage_backend_id' in changes and (changes['storage_backend_id'] or stores.BUILTIN) != (
            str(kb.storage_backend_id) if kb.storage_backend_id else stores.BUILTIN):
        raise Conflict('The storage backend of a knowledge base cannot change')
    if 'type' in changes and changes['type'] != kb.kb_type:
        raise Conflict('The type of a knowledge base cannot change')
    embedding = changes.get('embedding_model_id', kb.embedding_model_id)
    embedding = UUID(str(embedding)) if embedding else None
    if embedding != kb.embedding_model_id and embedding is not None:
        _authorize_embedding(db, tenant_id, user_id, embedding)
    indexing = changes.get('indexing_strategy', kb.indexing)
    chunk = changes.get('chunking_config') or {}
    normalized, _, _ = _check_settings(
        db, tenant_id, kb_type=kb.kb_type, indexing=indexing,
        vector_store_id=str(kb.vector_store_id) if kb.vector_store_id else None,
        storage_backend_id=str(kb.storage_backend_id) if kb.storage_backend_id else None,
        embedding_model_id=embedding, chunk_size=int(chunk.get('chunk_size', kb.chunk_size)),
        chunk_overlap=int(chunk.get('chunk_overlap', kb.chunk_overlap)),
        settings=changes['settings'] if isinstance(changes.get('settings'), dict) else kb.settings, user_id=user_id)
    graph_model_changed = (normalized.get('graph') and embedding != kb.embedding_model_id
                           and graph_config.parse(changes.get('settings') or kb.settings).mode == graph_config.MODE)
    graph_changed = graph_model_changed or normalized.get('graph') != bool(kb.indexing.get('graph')) or (
        isinstance(changes.get('settings'), dict) and changes['settings'].get('graph') != kb.settings.get('graph'))
    wiki_changed = normalized.get('wiki') and (not kb.indexing.get('wiki') or (
        isinstance(changes.get('settings'), dict)
        and changes['settings'].get('wiki_config') != (kb.settings or {}).get('wiki_config')))
    kb.indexing, kb.embedding_model_id = normalized, embedding
    kb.chunk_size = int(chunk.get('chunk_size', kb.chunk_size))
    kb.chunk_overlap = int(chunk.get('chunk_overlap', kb.chunk_overlap))
    if isinstance(changes.get('settings'), dict):
        kb.settings = dict(changes['settings'])
    kb.updated_at = utc_now()
    if wiki_changed:
        from .wiki_ingest import backfill
        backfill(db, kb)
    if graph_changed:
        from .graph.build import schedule_after_change
        schedule_after_change(db, kb, user_id)
    audit(db, tenant_id, user_id, 'knowledge_base.updated', access.KIND, str(kb.id), {})
    return kb


def list_bases(db: Session, tenant_id: UUID, user_id: UUID) -> list[KnowledgeBaseRecord]:
    require_membership(db, tenant_id, user_id)
    return access.readable_bases(db, tenant_id, user_id)


def recheck_agents(db: Session, kb: KnowledgeBaseRecord) -> None:
    """After a base narrows (visibility or audience), refuse the change while an agent that other members use
    would bind a base they cannot read (``kb_in_use``)."""
    from nexus_platform.agents.service import agents_exposing_base, check_binding_scope
    from nexus_platform.errors import InvalidConfiguration
    from nexus_platform.persistence.models import AgentRecord
    names = []
    for name in agents_exposing_base(db, kb):
        agent = db.scalar(select(AgentRecord).where(AgentRecord.tenant_id == kb.tenant_id, AgentRecord.name == name))
        try:
            check_binding_scope(db, agent)
        except InvalidConfiguration:
            names.append(name)
    if names:
        raise Conflict('kb_in_use: agents used by other members bind this base: ' + ', '.join(names))


def delete_base(db: Session, tenant_id: UUID, user_id: UUID, kb_id: UUID) -> None:
    kb = access.governable_base(db, kb_id, tenant_id, user_id)
    kb.status, kb.updated_at = 'deleting', utc_now()
    cancel_graph_builds(db, kb.id)
    deactivate_resource(db, tenant_id=tenant_id, kind=access.KIND, resource_id=str(kb.id), version_id=None)
    _queue(db, kb, kind='cleanup')
    audit(db, tenant_id, user_id, 'knowledge_base.deleted', access.KIND, str(kb.id), {})


def rebuild_base(db: Session, tenant_id: UUID, user_id: UUID, kb_id: UUID) -> int:
    """Re-index the current or latest version of every document (new chunking, new embedding model)."""
    kb = access.maintainable_base(db, kb_id, tenant_id, user_id)
    kb.embedding_dimension = None
    from .graph.build import schedule_after_change
    schedule_after_change(db, kb, user_id)
    count = 0
    for doc in db.scalars(select(KnowledgeDocumentRecord).where(KnowledgeDocumentRecord.kb_id == kb.id,
                                                              KnowledgeDocumentRecord.status == 'active')):
        version_id = doc.latest_version_id or doc.current_version_id
        if version_id is not None:
            reindex_version(db, kb, db.get(KnowledgeDocumentVersionRecord, version_id), user_id)
            count += 1
    audit(db, tenant_id, user_id, 'knowledge_base.rebuilt', access.KIND, str(kb.id), {'documents': count})
    return count


# ---------------------------------------------------------------- documents

def _queue(db: Session, kb: KnowledgeBaseRecord, *, kind: str, document_id: UUID | None = None,
           version_id: UUID | None = None) -> KnowledgeJobRecord:
    now = utc_now()
    job = KnowledgeJobRecord(id=new_id(), tenant_id=kb.tenant_id, kb_id=kb.id, document_id=document_id,
                             version_id=version_id, kind=kind, state='pending', attempts=0, available_at=now,
                             created_at=now, updated_at=now)
    db.add(job)
    from .jobs import enqueue_background
    enqueue_background(db, job)
    return job


def prepare_upload(db: Session, tenant_id: UUID, user_id: UUID, kb_id: UUID, filename: str, data: bytes,
                   max_bytes: int, *, folder: str = '') -> tuple[KnowledgeBaseRecord, str, KnowledgeDocumentRecord | None]:
    """Validate an upload; returns ``(kb, sha256, duplicate_document_or_None)``. No rows are written."""
    kb = access.maintainable_base(db, kb_id, tenant_id, user_id)
    filename = (filename or '').strip().replace('\\', '/').rsplit('/', 1)[-1]
    if not filename or len(filename) > 255:
        raise ValueError('filename must be 1-255 characters')
    if suffix_of(filename) not in SUPPORTED_SUFFIXES | media.media_suffixes() | {f'.{t}' for t in anydoc.EXTRA}:
        raise ValueError(f'unsupported document type: {suffix_of(filename) or "(none)"}; '
                         'more parser engines are planned (K4)')
    media.check_upload(media.config_of(kb), filename)
    if not data:
        raise ValueError('file is empty')
    if len(data) > max_bytes:
        raise ValueError(f'file exceeds the {max_bytes // (1024 * 1024)} MB upload limit')
    digest = hashlib.sha256(data).hexdigest()
    return kb, digest, find_upload_duplicate(db, kb.id, folder, digest)


def find_upload_duplicate(db: Session, kb_id: UUID, folder: str, digest: str) -> KnowledgeDocumentRecord | None:
    """Find an active upload with the same bytes in the selected directory."""
    return db.scalar(select(KnowledgeDocumentRecord).join(
        KnowledgeDocumentVersionRecord, KnowledgeDocumentVersionRecord.document_id == KnowledgeDocumentRecord.id
    ).where(KnowledgeDocumentVersionRecord.kb_id == kb_id, KnowledgeDocumentVersionRecord.content_hash == digest,
            KnowledgeDocumentRecord.folder_path == folder,
            KnowledgeDocumentVersionRecord.state != 'superseded', KnowledgeDocumentRecord.status == 'active')
        .order_by(KnowledgeDocumentRecord.created_at, KnowledgeDocumentRecord.id).limit(1))


def blob_key(kb: KnowledgeBaseRecord, document_id: UUID, version_id: UUID) -> str:
    return f'{kb.tenant_id}/{kb.id}/{document_id}/{version_id}'


def add_version(db: Session, kb: KnowledgeBaseRecord, user_id: UUID, filename: str, digest: str, size: int,
                document_id: UUID, version_id: UUID, *, folder: str = '', source_type: str = 'upload'
                ) -> tuple[KnowledgeDocumentRecord, KnowledgeDocumentVersionRecord]:
    """Create the document (or reuse the active one with this filename) and a pending version with a job.

    ``document_id``/``version_id`` are chosen by the caller before the file is stored under their key; an
    existing document with the same filename in the target folder keeps its own id.
    """
    filename = filename.strip().replace('\\', '/').rsplit('/', 1)[-1]
    now = utc_now()
    doc = db.scalar(select(KnowledgeDocumentRecord).where(
        KnowledgeDocumentRecord.kb_id == kb.id, KnowledgeDocumentRecord.folder_path == folder,
        KnowledgeDocumentRecord.filename == filename,
        KnowledgeDocumentRecord.status == 'active'))
    if doc is None:
        doc = KnowledgeDocumentRecord(id=document_id, tenant_id=kb.tenant_id, kb_id=kb.id, filename=filename,
                                      folder_path=folder, status='active', source_type=source_type,
                                      created_by=user_id, created_at=now, updated_at=now)
        db.add(doc)
        db.flush()
    number = (db.scalar(select(func.max(KnowledgeDocumentVersionRecord.version)).where(
        KnowledgeDocumentVersionRecord.document_id == doc.id)) or 0) + 1
    version = KnowledgeDocumentVersionRecord(
        id=version_id, tenant_id=kb.tenant_id, kb_id=kb.id, document_id=doc.id, version=number,
        content_hash=digest, blob_key=blob_key(kb, document_id, version_id), size=size,
        mime=mimetypes.guess_type(filename)[0] or '', state='pending', created_by=user_id, created_at=now,
        updated_at=now)
    db.add(version)
    db.flush()
    doc.latest_version_id, doc.updated_at = version.id, now
    organize.register_folder(db, kb.id, folder)
    _queue(db, kb, kind='index', document_id=doc.id, version_id=version.id)
    from .graph.build import cancel_running
    cancel_running(db, kb.id, message='文档正在更新，旧构建已取消，待索引完成后重建')
    audit(db, kb.tenant_id, user_id, 'knowledge_document.uploaded', 'knowledge_document', str(doc.id),
          {'kb_id': str(kb.id), 'version': number, 'size': size})
    return doc, version


MANUAL_MAX_RUNES = 200_000


def manual_filename(title: str) -> str:
    """WeKnora's manual file name rule: append ``.md`` when absent."""
    title = (title or '').strip().replace('\\', '/').rsplit('/', 1)[-1]
    if not title:
        raise ValueError('title must not be empty after a default title has been chosen')
    return title if title.lower().endswith('.md') else f'{title}.md'


def save_manual(db: Session, tenant_id: UUID, user_id: UUID, kb_id: UUID, *, document_id: UUID,
                version_id: UUID, title: str, content: str, status: str, tag_ids: Sequence[str] = ()
                ) -> tuple[KnowledgeDocumentRecord, KnowledgeDocumentVersionRecord]:
    """Create or update a manual Markdown document after its blob has been stored.

    ``draft`` creates a non-searchable version; ``publish`` queues indexing. A draft edit keeps the previously
    published version current and searchable until the new version becomes ready.
    """
    kb = access.lock_maintainable_base(db, kb_id, tenant_id, user_id)
    status = (status or 'draft').strip().lower()
    if status not in ('draft', 'publish'):
        raise ValueError('status must be draft or publish')
    if len(content) > MANUAL_MAX_RUNES:
        raise ValueError(f'content exceeds {MANUAL_MAX_RUNES} characters')
    if not content.strip():
        raise ValueError('content cannot be empty')
    title = (title or '').strip()
    if not title:
        title = f'Knowledge-{utc_now().strftime("%Y%m%d-%H%M%S")}'
    filename = manual_filename(title)
    known_tags = {str(t) for t in db.scalars(select(KnowledgeTagRecord.id).where(KnowledgeTagRecord.kb_id == kb.id))}
    wanted_tags = list(dict.fromkeys(str(t) for t in tag_ids))
    if any(t not in known_tags for t in wanted_tags):
        raise NotFound('Tag not found')

    now = utc_now()
    doc = db.get(KnowledgeDocumentRecord, document_id)
    if doc is not None and (doc.kb_id != kb.id or doc.status != 'active' or doc.source_type != 'manual'):
        raise NotFound('Manual document not found')
    if doc is None:
        clash = db.scalar(select(KnowledgeDocumentRecord.id).where(
            KnowledgeDocumentRecord.kb_id == kb.id, KnowledgeDocumentRecord.filename == filename,
            KnowledgeDocumentRecord.status == 'active'))
        if clash is not None:
            raise Conflict('A document with this title already exists')
        doc = KnowledgeDocumentRecord(id=document_id, tenant_id=kb.tenant_id, kb_id=kb.id, filename=filename,
                                      folder_path='', status='active', source_type='manual', tag_ids=wanted_tags,
                                      custom_metadata={}, created_by=user_id, created_at=now, updated_at=now)
        db.add(doc)
        db.flush()
    else:
        if doc.filename != filename:
            clash = db.scalar(select(KnowledgeDocumentRecord.id).where(
                KnowledgeDocumentRecord.kb_id == kb.id, KnowledgeDocumentRecord.filename == filename,
                KnowledgeDocumentRecord.status == 'active', KnowledgeDocumentRecord.id != doc.id))
            if clash is not None:
                raise Conflict('A document with this title already exists')
        doc.filename, doc.tag_ids = filename, wanted_tags

    number = (db.scalar(select(func.max(KnowledgeDocumentVersionRecord.version)).where(
        KnowledgeDocumentVersionRecord.document_id == doc.id)) or 0) + 1
    data = content.encode('utf-8')
    digest = hashlib.sha256(data).hexdigest()
    version = KnowledgeDocumentVersionRecord(
        id=version_id, tenant_id=kb.tenant_id, kb_id=kb.id, document_id=doc.id, version=number,
        content_hash=digest, blob_key=blob_key(kb, doc.id, version_id), size=len(data), mime='text/markdown',
        state='draft' if status == 'draft' else 'pending', created_by=user_id, created_at=now, updated_at=now)
    db.add(version)
    db.flush()
    doc.latest_version_id = version.id
    doc.updated_at = now
    doc.custom_metadata = {**(doc.custom_metadata or {}), 'format': 'markdown', 'status': status,
                           'version': number, 'updated_at': now.isoformat()}
    if status == 'publish':
        _queue(db, kb, kind='index', document_id=doc.id, version_id=version.id)
        from .graph.build import cancel_running
        cancel_running(db, kb.id, message='文档正在更新，旧构建已取消，待索引完成后重建')
    audit(db, tenant_id, user_id, 'knowledge_document.manual_saved', 'knowledge_document', str(doc.id),
          {'kb_id': str(kb.id), 'version': number, 'status': status})
    return doc, version


def readable_document(db: Session, tenant_id: UUID, user_id: UUID, document_id: UUID
                      ) -> tuple[KnowledgeBaseRecord, KnowledgeDocumentRecord]:
    doc = db.get(KnowledgeDocumentRecord, document_id)
    if doc is None or doc.status != 'active':
        raise NotFound('Document not found')
    kb = access.readable_base(db, doc.kb_id, tenant_id, user_id)
    return kb, doc


PARSE_STATUS_STATES = {
    'pending': ('draft', 'pending'),
    'processing': ('parsed', 'embedded'),
    'finalizing': ('embedded',),
    'completed': ('ready', 'superseded'),
    'failed': ('failed',),
    'cancelled': ('cancelled',),
}
SORT_FIELDS = {'created_at': KnowledgeDocumentRecord.created_at,
               'updated_at': KnowledgeDocumentRecord.updated_at,
               'file_name': KnowledgeDocumentRecord.filename,
               'filename': KnowledgeDocumentRecord.filename}


def list_documents(db: Session, tenant_id: UUID, user_id: UUID, kb_id: UUID, *, keyword: str = '',
                   offset: int = 0, limit: int = 50, tag_ids: Sequence[str] = (), folder: str | None = None,
                   recursive: bool = True, file_type: str = '', parse_status: str = '', source: str = '',
                   start_time: datetime | None = None, end_time: datetime | None = None,
                   sort_by: str = 'created_at', sort_order: str = 'desc'
                   ) -> tuple[list[KnowledgeDocumentRecord], int]:
    """List active documents with WeKnora's filters and ordering (created_at desc by default).

    ``parse_status`` is the WeKnora vocabulary, mapped onto the lifecycle states of the latest version. A
    ``source`` that is not one of ``manual``, ``url``, ``upload``/``web`` is matched against the channel kept
    in ``custom_metadata``; those rows are filtered in Python because JSON access differs between engines.
    """
    kb = access.readable_base(db, kb_id, tenant_id, user_id)
    query = select(KnowledgeDocumentRecord).where(KnowledgeDocumentRecord.kb_id == kb.id,
                                                  KnowledgeDocumentRecord.status == 'active')
    if keyword:
        escaped = keyword.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        query = query.where(KnowledgeDocumentRecord.filename.ilike(f'%{escaped}%', escape='\\'))
    if folder is not None:
        path = folder.strip('/')
        like = path.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        if not recursive:
            query = query.where(KnowledgeDocumentRecord.folder_path == path)
        elif path:
            query = query.where(or_(KnowledgeDocumentRecord.folder_path == path,
                                    KnowledgeDocumentRecord.folder_path.like(f'{like}/%', escape='\\')))
    if file_type:
        query = query.where(KnowledgeDocumentRecord.filename.ilike(f'%.{file_type.lstrip(".")}', escape='\\'))
    if parse_status:
        states = PARSE_STATUS_STATES.get(parse_status.strip().lower())
        if states is None:
            raise ValueError('invalid parse_status')
        query = query.outerjoin(
            KnowledgeDocumentVersionRecord,
            KnowledgeDocumentVersionRecord.id == KnowledgeDocumentRecord.latest_version_id)
        if parse_status.strip().lower() == 'pending':
            query = query.where(or_(KnowledgeDocumentVersionRecord.id.is_(None),
                                    KnowledgeDocumentVersionRecord.state.in_(states)))
        else:
            query = query.where(KnowledgeDocumentVersionRecord.state.in_(states))
    custom_source = ''
    if source:
        source_key = source.strip().lower()
        if source_key in ('manual', 'url'):
            query = query.where(KnowledgeDocumentRecord.source_type == source_key)
        elif source_key in ('upload', 'web', 'file', 'api'):
            query = query.where(KnowledgeDocumentRecord.source_type == 'upload')
        else:
            custom_source = source_key
    if start_time is not None:
        query = query.where(KnowledgeDocumentRecord.updated_at >= start_time)
    if end_time is not None:
        query = query.where(KnowledgeDocumentRecord.updated_at <= end_time)
    column = SORT_FIELDS.get(sort_by)
    if column is None:
        raise ValueError('invalid sort_by: must be updated_at, created_at, or file_name')
    order = sort_order.strip().lower()
    if order not in ('asc', 'desc'):
        raise ValueError('invalid sort_order: must be asc or desc')
    ordered = query.order_by(column.asc() if order == 'asc' else column.desc(),
                             KnowledgeDocumentRecord.id.asc() if order == 'asc' else KnowledgeDocumentRecord.id.desc())
    if tag_ids or custom_source:  # JSON containment differs by database; filter the already ordered rows in Python
        wanted = set(tag_ids)
        matching = [d for d in db.scalars(ordered)
                    if (not wanted or wanted & set(d.tag_ids or []))
                    and (not custom_source or str((d.custom_metadata or {}).get('channel') or '').lower() == custom_source)]
        start = max(0, offset)
        return matching[start:start + max(1, min(limit, 200))], len(matching)
    total = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()
    rows = db.scalars(ordered.offset(max(0, offset)).limit(max(1, min(limit, 200)))).all()
    return list(rows), total


def search_documents(db: Session, tenant_id: UUID, user_id: UUID, *, keyword: str = '', offset: int = 0,
                     limit: int = 20, file_types: Sequence[str] = ()
                     ) -> tuple[list[KnowledgeDocumentRecord], int]:
    """Search document-type bases the caller can read by file name/title (WeKnora ``GET /search``).

    Results are ordered by ``created_at DESC`` like WeKnora. ``url``/``html`` select URL-sourced documents;
    the other file types match the file extension and the aliases WeKnora groups (xlsx/xls, docx/doc,
    jpg/jpeg/png).
    """
    bases = [kb for kb in access.readable_bases(db, tenant_id, user_id) if kb.kb_type == 'document']
    if not bases:
        return [], 0
    query = select(KnowledgeDocumentRecord).where(
        KnowledgeDocumentRecord.kb_id.in_([kb.id for kb in bases]),
        KnowledgeDocumentRecord.status == 'active')
    if keyword:
        escaped = keyword.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        query = query.where(or_(KnowledgeDocumentRecord.filename.ilike(f'%{escaped}%', escape='\\')))
    extensions: set[str] = set()
    include_url = False
    for raw in file_types:
        value = raw.strip().lower().lstrip('.')
        if not value:
            continue
        if value in ('url', 'html'):
            include_url = True
            continue
        extensions.add(value)
        aliases = {'xlsx': ('xls',), 'xls': ('xlsx',), 'docx': ('doc',), 'doc': ('docx',),
                   'jpg': ('jpeg', 'png'), 'jpeg': ('jpg', 'png'), 'png': ('jpg', 'jpeg')}.get(value, ())
        extensions.update(aliases)
    if extensions or include_url:
        conditions = [KnowledgeDocumentRecord.filename.ilike(f'%.{ext}') for ext in sorted(extensions)]
        if include_url:
            conditions.append(KnowledgeDocumentRecord.source_type == 'url')
        query = query.where(or_(*conditions))
    total = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()
    rows = db.scalars(query.order_by(KnowledgeDocumentRecord.created_at.desc(), KnowledgeDocumentRecord.id.desc())
                      .offset(max(0, offset)).limit(max(1, min(limit, 100)))).all()
    return list(rows), total


SPAN_STAGES = ('docreader', 'chunking', 'embedding', 'multimodal', 'postprocess')


def document_spans(db: Session, tenant_id: UUID, user_id: UUID, document_id: UUID, attempt: int | None = None
                   ) -> dict[str, Any]:
    """Synthesize WeKnora's five-stage trace from the latest document version.

    Nexus does not persist per-stage processing spans. The response keeps the stable WeKnora contract by
    exposing a root and the five canonical stages. Terminal parse states are mirrored onto the synthetic
    stages; in-flight attempts keep the stages pending, exactly like WeKnora's placeholder tree.
    """
    _, doc = readable_document(db, tenant_id, user_id, document_id)
    versions = list(db.scalars(select(KnowledgeDocumentVersionRecord).where(
        KnowledgeDocumentVersionRecord.document_id == doc.id).order_by(KnowledgeDocumentVersionRecord.version)))
    latest_attempt = versions[-1].version if versions else 0
    current_attempt = attempt if attempt and attempt > 0 else latest_attempt
    version = next((row for row in versions if row.version == current_attempt), versions[-1] if versions else None)
    parse_status = _parse_status(version)
    state = version.state if version is not None else 'pending'
    terminal = {'ready': 'done', 'superseded': 'done', 'failed': 'failed', 'cancelled': 'cancelled'}.get(state)
    stage_status = terminal or 'pending'
    now = utc_now()
    changed = version.updated_at if version is not None else now
    if changed.tzinfo is None:
        changed = changed.replace(tzinfo=timezone.utc)
    root_id = f'knowledge:{doc.id}:{current_attempt}:root'
    children = [{'span_id': f'knowledge:{doc.id}:{current_attempt}:{name}', 'parent_span_id': root_id,
                 'name': name, 'kind': 'stage', 'status': stage_status, 'created_at': changed.isoformat(),
                 'updated_at': changed.isoformat(), 'children': []} for name in SPAN_STAGES]
    trace = {'span_id': root_id, 'name': 'knowledge_processing', 'kind': 'root', 'status': stage_status,
             'created_at': changed.isoformat(), 'updated_at': changed.isoformat(), 'children': children}
    current_stage = ''
    if state in ('pending', 'draft'):
        current_stage = 'docreader'
    elif state == 'parsed':
        current_stage = 'embedding'
    elif state == 'embedded':
        current_stage = 'postprocess'
    response: dict[str, Any] = {
        'knowledge_id': str(doc.id), 'attempt': current_attempt, 'latest_attempt': latest_attempt,
        'parse_status': parse_status, 'current_attempt': current_attempt, 'current_stage': current_stage,
        'trace': trace,
    }
    if state in ('draft', 'pending', 'parsed', 'embedded') and version is not None:
        response['last_activity_at'] = changed.isoformat()
        if utc_now() - changed >= timedelta(minutes=20):
            pending = db.scalar(select(KnowledgeJobRecord.id).where(
                KnowledgeJobRecord.version_id == version.id, KnowledgeJobRecord.state == 'pending').limit(1))
            response['stall_state'] = 'queued' if pending is not None else 'stalled'
    if state == 'failed' and version is not None and version.error_message:
        finished = version.updated_at if version.updated_at.tzinfo is not None else version.updated_at.replace(tzinfo=timezone.utc)
        error = {'stage': 'knowledge_processing', 'code': version.error_code or 'UNKNOWN',
                 'message': version.error_message, 'name': 'knowledge_processing',
                 'error_code': version.error_code or 'UNKNOWN', 'error_message': version.error_message,
                 'finished_at': finished.isoformat()}
        response['last_error'] = error
    return response


def move_targets(db: Session, tenant_id: UUID, user_id: UUID, source_kb_id: UUID
                 ) -> list[KnowledgeBaseRecord]:
    """Bases of the caller's space eligible for a move: same type/model, maintainable, not the source."""
    source = access.readable_base(db, source_kb_id, tenant_id, user_id)
    if source.tenant_id != tenant_id:
        raise Forbidden('No permission to access this knowledge base')
    return [kb for kb in access.readable_bases(db, tenant_id, user_id)
            if kb.id != source.id and kb.tenant_id == tenant_id and kb.kb_type == source.kb_type
            and kb.embedding_model_id == source.embedding_model_id
            and access.can_maintain(db, kb, user_id)]


def move_documents(db: Session, tenant_id: UUID, user_id: UUID, *, source_kb_id: UUID, target_kb_id: UUID,
                   knowledge_ids: Sequence[UUID], mode: str
                   ) -> tuple[KnowledgeTransferTaskRecord, list[str]]:
    """Validate and move up to 20 completed documents, then queue their index in the target base.

    The whole batch is checked before any row changes. ``reuse_vectors`` keeps chunk edits and re-embeds them
    into the target collection (Nexus indexes one collection per base); ``reparse`` drops the chunks and runs
    the normal parse pipeline again. Returns the task row and the moved version ids whose stale rows should be
    removed from the source collection by the caller.
    """
    if mode not in ('reuse_vectors', 'reparse'):
        raise ValueError('mode must be reuse_vectors or reparse')
    ids = list(dict.fromkeys(knowledge_ids))
    if not 1 <= len(ids) <= 20:
        raise ValueError('select 1-20 documents')
    if source_kb_id == target_kb_id:
        raise ValueError('source and target knowledge base cannot be the same')
    source = access.maintainable_base(db, source_kb_id, tenant_id, user_id)
    target = access.maintainable_base(db, target_kb_id, tenant_id, user_id)
    if source.kb_type != target.kb_type:
        raise Conflict('source and target knowledge bases must have the same type')
    if source.embedding_model_id != target.embedding_model_id:
        raise Conflict('source and target knowledge bases use different embedding models')
    if source.storage_backend_id != target.storage_backend_id:
        raise Conflict('source and target knowledge bases use different storage backends')
    if mode == 'reuse_vectors' and source.vector_store_id != target.vector_store_id:
        raise Conflict('source and target knowledge bases use different vector stores; use reparse mode')
    docs: list[KnowledgeDocumentRecord] = []
    for doc_id in ids:
        doc = db.get(KnowledgeDocumentRecord, doc_id)
        if doc is None or doc.status != 'active' or doc.kb_id != source.id:
            raise NotFound(f'Knowledge item {doc_id} does not belong to the source knowledge base')
        version = db.get(KnowledgeDocumentVersionRecord, doc.latest_version_id) if doc.latest_version_id else None
        if version is None or version.state != 'ready':
            raise Conflict(f'Knowledge item {doc_id} is not in completed status')
        docs.append(doc)
    now = utc_now()
    task = KnowledgeTransferTaskRecord(id=new_id(), tenant_id=tenant_id, kind='move', source_kb_id=source.id,
                                       target_kb_id=target.id, status='running', total=len(docs), processed=0,
                                       failed=0, message='Moving knowledge', created_at=now, updated_at=now)
    db.add(task)
    from .graph.build import cancel_running, schedule_after_change
    cancel_running(db, target.id, message='文档正在迁入，旧构建已取消，待索引完成后重建')
    stale_versions: list[str] = []
    for doc in docs:
        versions = list(db.scalars(select(KnowledgeDocumentVersionRecord).where(
            KnowledgeDocumentVersionRecord.document_id == doc.id)))
        for version in versions:
            stale_versions.append(str(version.id))
            version.kb_id = target.id
            db.execute(KnowledgeChunkRecord.__table__.update().where(
                KnowledgeChunkRecord.version_id == version.id).values(kb_id=target.id))
        latest = db.get(KnowledgeDocumentVersionRecord, doc.latest_version_id)
        assert latest is not None
        if mode == 'reparse':
            db.execute(KnowledgeChunkRecord.__table__.delete().where(
                KnowledgeChunkRecord.version_id == latest.id))
            latest.state, latest.chunk_count, latest.indexed_count = 'pending', 0, 0
        else:
            latest.state, latest.indexed_count = 'parsed', 0
        latest.error_code = latest.error_message = None
        latest.updated_at = now
        doc.kb_id, doc.updated_at = target.id, now
        _queue(db, target, kind='index', document_id=doc.id, version_id=latest.id)
    task.status, task.processed, task.message = 'completed', len(docs), 'Knowledge move task completed'
    task.updated_at = now
    audit(db, tenant_id, user_id, 'knowledge_document.moved', 'knowledge_base', str(target.id),
          {'source_kb_id': str(source.id), 'knowledge_ids': [str(d.id) for d in docs], 'mode': mode})
    schedule_after_change(db, source, user_id, message='文档已移出，正在按最新内容重建图谱')
    return task, stale_versions


def transfer_progress(db: Session, tenant_id: UUID, user_id: UUID, task_id: UUID) -> dict[str, Any]:
    """WeKnora-shaped progress of a move/copy task, with Unix-second timestamps."""
    require_membership(db, tenant_id, user_id)
    task = db.get(KnowledgeTransferTaskRecord, task_id)
    if task is None or task.tenant_id != tenant_id:
        raise NotFound('Task not found')
    progress = int(task.processed * 100 / task.total) if task.total else 0
    created = task.created_at if task.created_at.tzinfo is not None else task.created_at.replace(tzinfo=timezone.utc)
    updated = task.updated_at if task.updated_at.tzinfo is not None else task.updated_at.replace(tzinfo=timezone.utc)
    return {'task_id': str(task.id), 'source_kb_id': str(task.source_kb_id),
            'target_kb_id': str(task.target_kb_id), 'status': task.status, 'progress': progress,
            'total': task.total, 'processed': task.processed, 'failed': task.failed,
            'message': task.message, 'error': task.message if task.status == 'failed' else '',
            'created_at': int(created.timestamp()), 'updated_at': int(updated.timestamp())}


def duplicate_base(db: Session, tenant_id: UUID, user_id: UUID, kb_id: UUID) -> KnowledgeBaseRecord:
    """Copy only the settings (not documents, chunks, shares, pin or generated description)."""
    source = access.readable_base(db, kb_id, tenant_id, user_id)
    if source.tenant_id != tenant_id or not access.can_manage(db, source, user_id):
        raise Forbidden('You cannot duplicate this knowledge base')
    name = f'{source.name} 副本'
    candidate, index = name, 2
    while db.scalar(select(KnowledgeBaseRecord.id).where(
            KnowledgeBaseRecord.tenant_id == tenant_id, KnowledgeBaseRecord.name == candidate,
            KnowledgeBaseRecord.status == 'active')) is not None:
        candidate, index = f'{name} {index}', index + 1
    target = create_base(db, tenant_id, user_id, name=candidate, description=source.description,
                         kb_type=source.kb_type, indexing=dict(source.indexing),
                         vector_store_id=str(source.vector_store_id) if source.vector_store_id else None,
                         storage_backend_id=str(source.storage_backend_id) if source.storage_backend_id else None,
                         embedding_model_id=source.embedding_model_id, chunk_size=source.chunk_size,
                         chunk_overlap=source.chunk_overlap, settings=dict(source.settings),
                         ownership=source.ownership, visibility=source.visibility)
    audit(db, tenant_id, user_id, 'knowledge_base.duplicated', 'knowledge_base', str(target.id),
          {'source_kb_id': str(source.id)})
    return target


def prepare_copy(db: Session, tenant_id: UUID, user_id: UUID, *, source_kb_id: UUID,
                 target_kb_id: UUID | None = None,
                 task_id: UUID | None = None) -> tuple[KnowledgeTransferTaskRecord, KnowledgeBaseRecord,
                                                       KnowledgeBaseRecord, list[tuple[str, str]], list[UUID]]:
    """Create the target and copy its rows; return blob moves to finish after the transaction commits.

    WeKnora ``POST /knowledge-bases/copy`` clones a base into a new base (or resumes an empty reserved
    target). This is the database half: tags, documents, their latest version and chunks, and FAQ entries are
    written with new ids. Versions stay ``draft`` and are not queued until :func:`finish_copy` has copied the
    stored files, so the worker can never read a target version whose blob is missing.

    The returned pairs are ``(source_blob_key, target_blob_key)``. The caller copies them with the source and
    target blob stores, then calls :func:`finish_copy` (or :func:`fail_copy`).
    """
    source = access.readable_base(db, source_kb_id, tenant_id, user_id)
    if source.tenant_id != tenant_id:
        raise Forbidden('No permission to copy this knowledge base')
    now = utc_now()
    if target_kb_id is not None:
        target = access.maintainable_base(db, target_kb_id, tenant_id, user_id)
        if target.kb_type != source.kb_type:
            raise Conflict('source and target knowledge bases must have the same type')
        if target.embedding_model_id != source.embedding_model_id:
            raise Conflict('source and target knowledge bases use different embedding models')
        active_docs = db.scalar(select(func.count()).select_from(KnowledgeDocumentRecord).where(
            KnowledgeDocumentRecord.kb_id == target.id, KnowledgeDocumentRecord.status == 'active'))
        active_faq = db.scalar(select(func.count()).select_from(FaqEntryRecord).where(
            FaqEntryRecord.kb_id == target.id, FaqEntryRecord.status == 'active'))
        if active_docs or active_faq:
            raise Conflict('target knowledge base is not empty; copying replaces an existing base is not supported')
    else:
        name = f'{source.name} 副本'
        candidate, index = name, 2
        while db.scalar(select(KnowledgeBaseRecord.id).where(
                KnowledgeBaseRecord.tenant_id == tenant_id, KnowledgeBaseRecord.name == candidate,
                KnowledgeBaseRecord.status == 'active')) is not None:
            candidate, index = f'{name} {index}', index + 1
        target = create_base(db, tenant_id, user_id, name=candidate, description=source.description,
                             kb_type=source.kb_type, indexing=dict(source.indexing),
                             vector_store_id=str(source.vector_store_id) if source.vector_store_id else None,
                             storage_backend_id=str(source.storage_backend_id) if source.storage_backend_id else None,
                             embedding_model_id=source.embedding_model_id, chunk_size=source.chunk_size,
                             chunk_overlap=source.chunk_overlap, settings=dict(source.settings),
                             ownership=access.PERSONAL, visibility=access.PRIVATE)

    tag_map: dict[UUID, UUID] = {}
    target_tags = {tag.name.casefold(): tag for tag in db.scalars(select(KnowledgeTagRecord).where(
        KnowledgeTagRecord.kb_id == target.id))}
    for tag in db.scalars(select(KnowledgeTagRecord).where(KnowledgeTagRecord.kb_id == source.id)):
        copied = target_tags.get(tag.name.casefold())
        if copied is None:
            copied = KnowledgeTagRecord(id=new_id(), tenant_id=target.tenant_id, kb_id=target.id, name=tag.name,
                                        color=tag.color, sort_order=tag.sort_order, created_by=user_id,
                                        created_at=now)
            db.add(copied)
            target_tags[tag.name.casefold()] = copied
        tag_map[tag.id] = copied.id

    pairs: list[tuple[str, str]] = []
    version_ids: list[UUID] = []
    copied_documents = 0
    if source.kb_type == 'faq':
        for entry in db.scalars(select(FaqEntryRecord).where(
                FaqEntryRecord.kb_id == source.id, FaqEntryRecord.status == 'active')):
            db.add(FaqEntryRecord(
                id=new_id(), tenant_id=target.tenant_id, kb_id=target.id, category=entry.category,
                tag_id=tag_map.get(entry.tag_id) if entry.tag_id else None,
                standard_question=entry.standard_question, question_key=entry.question_key,
                similar_questions=list(entry.similar_questions or []),
                negative_questions=list(entry.negative_questions or []), answers=list(entry.answers or []),
                answer_strategy=entry.answer_strategy, enabled=entry.enabled, recommended=entry.recommended,
                status='active', index_state='pending', index_attempts=0, index_error=None,
                created_by=user_id, created_at=now, updated_at=now))
            copied_documents += 1
    else:
        docs = list(db.scalars(select(KnowledgeDocumentRecord).where(
            KnowledgeDocumentRecord.kb_id == source.id, KnowledgeDocumentRecord.status == 'active')))
        for doc in docs:
            version = db.get(KnowledgeDocumentVersionRecord, doc.latest_version_id) if doc.latest_version_id else None
            if version is None or version.state != 'ready':
                raise Conflict(f'Knowledge item {doc.id} is not in completed status')
            document_id, version_id = new_id(), new_id()
            copied_doc = KnowledgeDocumentRecord(
                id=document_id, tenant_id=target.tenant_id, kb_id=target.id, filename=doc.filename,
                current_version_id=None, latest_version_id=version_id, status='active',
                tag_ids=[str(tag_map[UUID(value)]) for value in (doc.tag_ids or [])
                         if _is_uuid_text(value) and UUID(value) in tag_map],
                folder_path=doc.folder_path, custom_metadata=dict(doc.custom_metadata or {}),
                source_type=doc.source_type, created_by=user_id, created_at=now, updated_at=now)
            copied_version = KnowledgeDocumentVersionRecord(
                id=version_id, tenant_id=target.tenant_id, kb_id=target.id, document_id=document_id,
                version=1, content_hash=version.content_hash,
                blob_key=blob_key(target, document_id, version_id), size=version.size, mime=version.mime,
                state='draft', chunk_count=version.chunk_count, summary=version.summary,
                enrichment=dict(version.enrichment or {}), indexed_count=0,
                error_code=None, error_message=None, created_by=user_id, created_at=now, updated_at=now)
            db.add_all([copied_doc, copied_version])
            # Chunks reference the new version; flush it first so SQLite's immediate FK check sees the parent.
            db.flush()
            source_chunks = list(db.scalars(select(KnowledgeChunkRecord).where(
                KnowledgeChunkRecord.version_id == version.id).order_by(KnowledgeChunkRecord.ordinal)))
            chunk_map: dict[UUID, UUID] = {}
            copied_chunks: list[tuple[KnowledgeChunkRecord, UUID | None]] = []
            for chunk in source_chunks:
                chunk_id = new_id()
                chunk_map[chunk.id] = chunk_id
                copied_chunks.append((KnowledgeChunkRecord(
                    id=chunk_id, kb_id=target.id, version_id=version_id, ordinal=chunk.ordinal,
                    content=chunk.content, content_hash=text_hash(chunk.content), source_content=chunk.source_content,
                    content_revision=chunk.content_revision, index_status=chunk.index_status,
                    last_editor_id=chunk.last_editor_id, page=chunk.page, section=list(chunk.section or []),
                    char_start=chunk.char_start, char_end=chunk.char_end, parent_id=None,
                    indexed=chunk.indexed, is_enabled=chunk.is_enabled,
                    questions=list(chunk.questions or [])), chunk.parent_id))
            for copied, parent in copied_chunks:
                copied.parent_id = chunk_map.get(parent) if parent else None
                db.add(copied)
            pairs.append((version.blob_key, copied_version.blob_key))
            version_ids.append(version_id)
            copied_documents += 1

    task = KnowledgeTransferTaskRecord(
        id=task_id or new_id(), tenant_id=tenant_id, kind='copy', source_kb_id=source.id,
        target_kb_id=target.id, status='running', total=copied_documents, processed=0, failed=0,
        message='Copying knowledge base', created_at=now, updated_at=now)
    db.add(task)
    audit(db, tenant_id, user_id, 'knowledge_base.copy_started', 'knowledge_base', str(target.id),
          {'source_kb_id': str(source.id), 'task_id': str(task.id), 'total': copied_documents})
    db.flush()
    return task, source, target, pairs, version_ids


def finish_copy(db: Session, task_id: UUID, version_ids: Sequence[UUID]) -> None:
    """Activate copied versions and queue their index after their blobs are stored."""
    task = db.get(KnowledgeTransferTaskRecord, task_id)
    if task is None:
        raise NotFound('Task not found')
    kb = db.get(KnowledgeBaseRecord, task.target_kb_id)
    if kb is None:
        raise NotFound('Target knowledge base not found')
    from .graph.build import cancel_running
    cancel_running(db, kb.id, message='文档正在复制到知识库，旧构建已取消，待索引完成后重建')
    now = utc_now()
    for version_id in version_ids:
        version = db.get(KnowledgeDocumentVersionRecord, version_id)
        if version is None:
            continue
        version.state = 'parsed'
        version.indexed_count = 0
        version.updated_at = now
        _queue(db, kb, kind='index', document_id=version.document_id, version_id=version.id)
    task.status, task.processed, task.message = 'completed', task.total, 'Knowledge base copy task completed'
    task.updated_at = now


def fail_copy(db: Session, task_id: UUID, message: str) -> None:
    task = db.get(KnowledgeTransferTaskRecord, task_id)
    if task is None:
        return
    task.status, task.message, task.updated_at = 'failed', message[:2000], utc_now()


def _is_uuid_text(value: Any) -> bool:
    try:
        UUID(str(value))
    except ValueError:
        return False
    return True


def list_versions(db: Session, tenant_id: UUID, user_id: UUID, document_id: UUID
                  ) -> list[KnowledgeDocumentVersionRecord]:
    _, doc = readable_document(db, tenant_id, user_id, document_id)
    return list(db.scalars(select(KnowledgeDocumentVersionRecord).where(
        KnowledgeDocumentVersionRecord.document_id == doc.id).order_by(KnowledgeDocumentVersionRecord.version.desc())))


def reindex_version(db: Session, kb: KnowledgeBaseRecord, version: KnowledgeDocumentVersionRecord,
                    user_id: UUID) -> None:
    """Reset a version to ``pending`` and queue a new index job (used by retry and rebuild)."""
    from .graph.build import cancel_running
    cancel_running(db, kb.id, message='文档正在重新索引，旧构建已取消，待索引完成后重建')
    db.execute(KnowledgeChunkRecord.__table__.delete().where(KnowledgeChunkRecord.version_id == version.id))
    version.state, version.chunk_count, version.indexed_count = 'pending', 0, 0
    version.error_code = version.error_message = None
    version.updated_at = utc_now()
    for job in db.scalars(select(KnowledgeJobRecord).where(KnowledgeJobRecord.version_id == version.id,
                                                         KnowledgeJobRecord.state == 'pending')):
        job.state = 'cancelled'
    _queue(db, kb, kind='index', document_id=version.document_id, version_id=version.id)


def retry_document(db: Session, tenant_id: UUID, user_id: UUID, document_id: UUID) -> KnowledgeDocumentVersionRecord:
    kb, doc = readable_document(db, tenant_id, user_id, document_id)
    kb = access.maintainable_base(db, kb.id, tenant_id, user_id)
    version = db.get(KnowledgeDocumentVersionRecord, doc.latest_version_id) if doc.latest_version_id else None
    if version is None or version.state not in ('failed', 'ready', 'cancelled'):
        raise Conflict('Only a failed, cancelled or indexed version can be re-indexed')
    reindex_version(db, kb, version, user_id)
    audit(db, tenant_id, user_id, 'knowledge_document.retried', 'knowledge_document', str(doc.id), {})
    return version


def cancel_parse(db: Session, tenant_id: UUID, user_id: UUID, document_id: UUID
                 ) -> KnowledgeDocumentVersionRecord:
    """Cancel an in-flight parse (WeKnora semantics).

    ``pending``/``parsed``/``embedded`` are cancellable, a repeated call on ``cancelled`` is idempotent, and a
    completed, failed or deleting document is refused. Chunks and index rows already written stay in place so
    a later reparse can reuse them.
    """
    doc = db.get(KnowledgeDocumentRecord, document_id)
    if doc is None:
        raise NotFound('Document not found')
    kb = access.readable_base(db, doc.kb_id, tenant_id, user_id)
    if doc.status == 'deleting':
        raise Conflict('The document is being deleted and cannot be cancelled')
    kb = access.maintainable_base(db, kb.id, tenant_id, user_id)
    version = db.get(KnowledgeDocumentVersionRecord, doc.latest_version_id) if doc.latest_version_id else None
    if version is None:
        raise Conflict('The document has no version to cancel')
    if version.state == 'cancelled':
        return version
    if version.state in ('ready', 'superseded', 'failed'):
        raise Conflict('Parsing has already finished and cannot be cancelled')
    if version.state not in ('draft', 'pending', 'parsed', 'embedded'):
        raise Conflict('Only a parsing document can be cancelled')
    now = utc_now()
    version.state, version.error_message, version.updated_at = 'cancelled', '用户已取消解析', now
    for job in db.scalars(select(KnowledgeJobRecord).where(
            KnowledgeJobRecord.version_id == version.id, KnowledgeJobRecord.state == 'pending')):
        job.state, job.updated_at = 'cancelled', now
    audit(db, tenant_id, user_id, 'knowledge_document.parse_cancelled', 'knowledge_document', str(doc.id),
          {'kb_id': str(kb.id)})
    return version


def _delete_document(db: Session, kb: KnowledgeBaseRecord, doc: KnowledgeDocumentRecord, user_id: UUID) -> None:
    doc.status, doc.updated_at = 'deleting', utc_now()
    _queue(db, kb, kind='cleanup', document_id=doc.id)
    from .wiki_ingest import schedule as schedule_wiki
    schedule_wiki(db, kb, None, doc.id)  # a wiki base removes the document's facts from its pages
    audit(db, kb.tenant_id, user_id, 'knowledge_document.deleted', 'knowledge_document', str(doc.id),
          {'kb_id': str(kb.id)})


def delete_document(db: Session, tenant_id: UUID, user_id: UUID, document_id: UUID) -> None:
    kb, doc = readable_document(db, tenant_id, user_id, document_id)
    kb = access.maintainable_base(db, kb.id, tenant_id, user_id)
    _delete_document(db, kb, doc, user_id)
    from .graph.build import schedule_after_change
    schedule_after_change(db, kb, user_id, message='文档已删除，正在按最新内容重建图谱')


def _batch_documents(db: Session, tenant_id: UUID, user_id: UUID, kb_id: UUID,
                     ids: Sequence[UUID]) -> tuple[KnowledgeBaseRecord, list[KnowledgeDocumentRecord]]:
    """Validate a WeKnora batch: de-duplicated, at most 200, every document belongs to the same base."""
    kb = access.maintainable_base(db, kb_id, tenant_id, user_id)
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        raise ValueError('ids cannot be empty')
    if len(wanted) > 200:
        raise ValueError('too many ids (max 200 per batch)')
    rows = list(db.scalars(select(KnowledgeDocumentRecord).where(
        KnowledgeDocumentRecord.id.in_(wanted), KnowledgeDocumentRecord.status == 'active')))
    if len(rows) != len(wanted):
        raise NotFound('One or more knowledge entries not found')
    if any(doc.kb_id != kb.id for doc in rows):
        raise Conflict('Every document must belong to the requested knowledge base')
    return kb, rows


def batch_delete_documents(db: Session, tenant_id: UUID, user_id: UUID, kb_id: UUID,
                           ids: Sequence[UUID]) -> tuple[str, int]:
    """WeKnora batch-delete: mark every document deleting and return ``(task_id, deleted_count)``."""
    kb, docs = _batch_documents(db, tenant_id, user_id, kb_id, ids)
    task_id = str(new_id())
    for doc in docs:
        _delete_document(db, kb, doc, user_id)
    from .graph.build import schedule_after_change
    schedule_after_change(db, kb, user_id, message='文档已批量删除，正在按最新内容重建图谱')
    return task_id, len(docs)


def batch_reparse_documents(db: Session, tenant_id: UUID, user_id: UUID, kb_id: UUID,
                            ids: Sequence[UUID]) -> tuple[str, int]:
    """WeKnora batch-reparse: queue every completed/cancelled document again and return the task id."""
    kb, docs = _batch_documents(db, tenant_id, user_id, kb_id, ids)
    task_id = str(new_id())
    for doc in docs:
        version = db.get(KnowledgeDocumentVersionRecord, doc.latest_version_id) if doc.latest_version_id else None
        if version is None:
            raise Conflict(f'Knowledge item {doc.id} has no version to reparse')
        reindex_version(db, kb, version, user_id)
    return task_id, len(docs)


def clear_base_documents(db: Session, tenant_id: UUID, user_id: UUID, kb_id: UUID) -> int:
    """WeKnora clear-contents: the base owner/manager deletes every document, the base itself stays."""
    kb = access.manageable_base(db, kb_id, tenant_id, user_id)
    docs = list(db.scalars(select(KnowledgeDocumentRecord).where(
        KnowledgeDocumentRecord.kb_id == kb.id, KnowledgeDocumentRecord.status == 'active')))
    for doc in docs:
        _delete_document(db, kb, doc, user_id)
    if docs:
        from .graph.build import schedule_after_change
        schedule_after_change(db, kb, user_id, message='全部文档已删除，正在按最新内容重建图谱')
    return len(docs)


def move_documents_to_folder(db: Session, tenant_id: UUID, user_id: UUID, kb_id: UUID,
                             ids: Sequence[UUID], folder_path: str | None) -> tuple[int, str]:
    """WeKnora ``POST /knowledge/folder``: re-file documents without reparsing."""
    _, docs = _batch_documents(db, tenant_id, user_id, kb_id, ids)
    folder = organize.clean_folder(folder_path)
    moved = organize.organize_documents(db, tenant_id, user_id, kb_id, [doc.id for doc in docs],
                                        {'folder_path': folder})
    return moved, folder


def chunks_of(db: Session, tenant_id: UUID, user_id: UUID, document_id: UUID, *, offset: int = 0,
              limit: int = 50) -> tuple[list[KnowledgeChunkRecord], int]:
    """Chunks of the document's current version (WeKnora default: searchable text only)."""
    _, doc = readable_document(db, tenant_id, user_id, document_id)
    if doc.current_version_id is None:
        return [], 0
    query = select(KnowledgeChunkRecord).where(KnowledgeChunkRecord.version_id == doc.current_version_id,
                                               KnowledgeChunkRecord.indexed.is_(True))
    total = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()
    rows = db.scalars(query.order_by(KnowledgeChunkRecord.ordinal).offset(max(0, offset))
                      .limit(max(1, min(limit, 200)))).all()
    return list(rows), total


def update_document(db: Session, tenant_id: UUID, user_id: UUID, document_id: UUID, changes: dict[str, Any]
                    ) -> KnowledgeDocumentRecord:
    """Update the WeKnora document fields kept in Nexus: title, summary/description and custom metadata."""
    kb, doc = readable_document(db, tenant_id, user_id, document_id)
    kb = access.maintainable_base(db, kb.id, tenant_id, user_id)
    if 'title' in changes and changes['title'] is not None:
        title = str(changes['title']).strip().replace('\\', '/').rsplit('/', 1)[-1]
        if not title or len(title) > 255:
            raise ValueError('title must be 1-255 characters')
        clash = db.scalar(select(KnowledgeDocumentRecord.id).where(
            KnowledgeDocumentRecord.kb_id == kb.id, KnowledgeDocumentRecord.folder_path == doc.folder_path,
            KnowledgeDocumentRecord.filename == title, KnowledgeDocumentRecord.status == 'active',
            KnowledgeDocumentRecord.id != doc.id))
        if clash is not None:
            raise Conflict('A document with this title already exists in the folder')
        doc.filename = title
    version = db.get(KnowledgeDocumentVersionRecord, doc.current_version_id or doc.latest_version_id)
    if 'description' in changes and version is not None:
        description = changes['description']
        version.summary = str(description).strip() if description not in (None, '') else None
        version.enrichment = {**(version.enrichment or {}), 'summary': 'done' if version.summary else 'none'}
        version.updated_at = utc_now()
    if 'custom_metadata' in changes:
        doc.custom_metadata = organize.clean_metadata(changes['custom_metadata'])
    doc.updated_at = utc_now()
    audit(db, tenant_id, user_id, 'knowledge_document.updated', 'knowledge_document', str(doc.id),
          {'fields': sorted(changes)})
    return doc


def regenerate_summary(db: Session, tenant_id: UUID, user_id: UUID, document_id: UUID
                       ) -> KnowledgeDocumentRecord:
    """Queue a fresh summary for the current version; the model must be configured on the base."""
    from .enrich import models_of, schedule

    kb, doc = readable_document(db, tenant_id, user_id, document_id)
    kb = access.maintainable_base(db, kb.id, tenant_id, user_id)
    version = db.get(KnowledgeDocumentVersionRecord, doc.current_version_id or doc.latest_version_id)
    if version is None:
        raise Conflict('Document has no version to summarize')
    if models_of(kb.settings)['summary'] is None:
        raise Conflict('summary model is not configured')
    version.enrichment = {**(version.enrichment or {}), 'summary': 'pending'}
    version.updated_at = utc_now()
    schedule(db, kb, version.id, doc.id)
    audit(db, tenant_id, user_id, 'knowledge_document.summary_regenerated', 'knowledge_document', str(doc.id), {})
    return doc


def chunk_view(chunk: KnowledgeChunkRecord, knowledge_id: UUID | None = None) -> dict[str, Any]:
    from .chunks import chunk_view as view

    return view(chunk, knowledge_id)


def cancel_graph_builds(db: Session, kb_id: UUID) -> None:
    """Stop unfinished graph builds and their unified jobs when a base is deleted."""
    from .graph.build import cancel_unfinished
    cancel_unfinished(db, kb_id)


# Implemented here (capability catalog, decision 5).
capabilities.mark_available('kb_type', 'document')
capabilities.mark_available('kb_type', 'faq')
for _llm_feature in ('summary', 'question_generation', 'auto_tag', 'profile'):
    capabilities.mark_available('kb_feature', _llm_feature)
for _org_feature in ('tags', 'folders', 'pin', 'synonyms', 'structure_tools'):
    capabilities.mark_available('kb_feature', _org_feature)
for _chunk_feature in ('chunking_strategy', 'parent_child', 'chunking_debug'):
    capabilities.mark_available('kb_feature', _chunk_feature)
for _faq_feature in ('faq_entries', 'faq_import'):
    capabilities.mark_available('kb_feature', _faq_feature)
capabilities.mark_available('indexing', 'vector')
capabilities.mark_available('indexing', 'keyword')
capabilities.mark_available('parser_engine', 'builtin')
for _feature in ('documents', 'upload', 'chunking', 'embedding_model'):
    capabilities.mark_available('kb_feature', _feature)
capabilities.mark_available('indexing', 'graph')
from .graph import microsoft as _microsoft  # noqa: E402
for _mode in graph_config.MODES:
    if _mode != _microsoft.MODE or _microsoft.available():
        capabilities.mark_available('graph_mode', _mode, verified=_mode != _microsoft.MODE)
from .graph import neo4j as _neo4j  # noqa: E402,F401  (registers the neo4j graph store in the catalog)
capabilities.mark_available('graph_store', 'builtin')
for _feature in ('graph_settings', 'graph_browser'):
    capabilities.mark_available('kb_feature', _feature)
capabilities.mark_available('kb_feature', 'rerank', verified=False)
for _wiki_item in ('kb_type', 'indexing'):
    capabilities.mark_available(_wiki_item, 'wiki', verified=False)
capabilities.mark_available('kb_feature', 'wiki_pages', verified=False)

"""Editable document chunks, immutable revisions and generated questions (WeKnora parity).

Chunk text is stored in ``knowledge_chunks`` and mirrored into the base's vector store. A user edit:

1. checks ``expected_revision`` (HTTP 409 on a stale value);
2. snapshots the old content and enabled flag into ``knowledge_chunk_revisions``;
3. increments ``content_revision`` and marks ``index_status='processing'``;
4. rebuilds the parent body when the edited chunk is a child;
5. deletes and rewrites the chunk's row plus all generated-question rows in the vector store.

Generated questions are stored as ``{id, question, content_revision}`` objects. They survive content edits so the
old phrasing remains searchable; the UI marks a question stale when its revision differs from the chunk body.
Only text chunks may be edited: parent-text chunks are context containers, not searchable text.
"""
from __future__ import annotations

from typing import Any, Iterable, Sequence
from uuid import UUID

from sqlalchemy import false, func, or_, select
from sqlalchemy.orm import Session

from nexus_core.platform import new_id, utc_now
from nexus_knowledge import enrich as prompts
from nexus_knowledge.index import IndexRow, collection_name
from nexus_knowledge.text import tokenize
from nexus_platform.errors import Conflict, NotFound
from nexus_platform.persistence.models import (KnowledgeBaseRecord, KnowledgeChunkRecord,
                                               KnowledgeChunkRevisionRecord, KnowledgeDocumentRecord,
                                               KnowledgeDocumentVersionRecord)
from .hashing import text_hash
from . import access, embedding, stores
from .enrich import models_of
from .graph import llm

MAX_EDITABLE_CHUNK_BYTES = 200_000


def question_records(chunk: KnowledgeChunkRecord) -> list[dict[str, Any]]:
    """Normalize legacy string questions and current objects into WeKnora's generated-question shape."""
    out: list[dict[str, Any]] = []
    for index, raw in enumerate(chunk.questions or []):
        if isinstance(raw, str):
            question = raw.strip()
            if question:
                out.append({'id': f'legacy-{chunk.id}-{index}', 'question': question})
            continue
        if not isinstance(raw, dict):
            continue
        question = str(raw.get('question') or '').strip()
        if not question:
            continue
        item: dict[str, Any] = {'id': str(raw.get('id') or f'legacy-{chunk.id}-{index}'), 'question': question}
        revision = raw.get('content_revision')
        if isinstance(revision, int):
            item['content_revision'] = revision
        out.append(item)
    return out


def chunk_view(chunk: KnowledgeChunkRecord, knowledge_id: UUID | str | None = None) -> dict[str, Any]:
    questions = question_records(chunk)
    chunk_type = 'text' if chunk.indexed else 'parent_text'
    return {
        'id': str(chunk.id), 'knowledge_id': str(knowledge_id) if knowledge_id else None,
        'ordinal': chunk.ordinal, 'chunk_index': chunk.ordinal, 'content': chunk.content,
        'content_revision': chunk.content_revision, 'index_status': chunk.index_status,
        'is_enabled': chunk.is_enabled, 'last_editor_id': chunk.last_editor_id,
        'page': chunk.page, 'section': list(chunk.section), 'char_start': chunk.char_start,
        'char_end': chunk.char_end, 'parent_chunk_id': str(chunk.parent_id) if chunk.parent_id else '',
        'chunk_type': chunk_type, 'indexed': chunk.indexed, 'metadata': {'generated_questions': questions},
        'generated_questions': questions, 'questions': [item['question'] for item in questions],
    }


def revision_view(row: KnowledgeChunkRevisionRecord) -> dict[str, Any]:
    return {'id': str(row.id), 'tenant_id': str(row.tenant_id), 'knowledge_base_id': str(row.kb_id),
            'knowledge_id': str(row.knowledge_id), 'chunk_id': str(row.chunk_id), 'revision': row.revision,
            'content': row.content, 'is_enabled': row.is_enabled, 'editor_id': row.editor_id,
            'edit_source': row.edit_source, 'edited_at': row.edited_at.isoformat(),
            'created_at': row.created_at.isoformat()}


def _chunk_type(db: Session, chunk: KnowledgeChunkRecord) -> str:
    """Parents are stored with ``indexed = False``; every searchable child/ordinary chunk is text."""
    return 'text' if chunk.indexed else 'parent_text'


def loaded_chunk(db: Session, tenant_id: UUID, user_id: UUID, chunk_id: UUID, *, write: bool
                 ) -> tuple[KnowledgeBaseRecord, KnowledgeDocumentRecord, KnowledgeDocumentVersionRecord,
                            KnowledgeChunkRecord]:
    """Load a chunk of the document's current version and authorize the caller."""
    chunk = db.get(KnowledgeChunkRecord, chunk_id)
    if chunk is None:
        raise NotFound('Chunk not found')
    version = db.get(KnowledgeDocumentVersionRecord, chunk.version_id)
    doc = db.get(KnowledgeDocumentRecord, version.document_id) if version is not None else None
    if doc is None or doc.status != 'active' or doc.current_version_id != chunk.version_id:
        raise NotFound('Chunk not found')
    kb = access.maintainable_base(db, doc.kb_id, tenant_id, user_id) if write else access.readable_base(
        db, doc.kb_id, tenant_id, user_id)
    return kb, doc, version, chunk


def list_chunk_revisions(db: Session, tenant_id: UUID, user_id: UUID, chunk_id: UUID
                         ) -> list[KnowledgeChunkRevisionRecord]:
    _, _, _, chunk = loaded_chunk(db, tenant_id, user_id, chunk_id, write=False)
    return list(db.scalars(select(KnowledgeChunkRevisionRecord).where(
        KnowledgeChunkRevisionRecord.chunk_id == chunk.id).order_by(
        KnowledgeChunkRevisionRecord.revision.desc())))


def get_chunk(db: Session, tenant_id: UUID, user_id: UUID, chunk_id: UUID
              ) -> tuple[KnowledgeChunkRecord, KnowledgeDocumentRecord]:
    _, doc, _, chunk = loaded_chunk(db, tenant_id, user_id, chunk_id, write=False)
    return chunk, doc


def _chunk_type_filter(chunk_types: Sequence[str]):
    clauses = []
    for chunk_type in chunk_types:
        if chunk_type == 'text':
            clauses.append(KnowledgeChunkRecord.indexed.is_(True))
        elif chunk_type == 'parent_text':
            clauses.append(KnowledgeChunkRecord.indexed.is_(False))
    return or_(*clauses) if clauses else false()


def list_chunks(db: Session, tenant_id: UUID, user_id: UUID, document_id: UUID, *,
                chunk_types: Sequence[str] = ('text',), offset: int = 0, limit: int = 10
                ) -> tuple[list[KnowledgeChunkRecord], int]:
    """WeKnora paged chunk listing: ``text`` by default, ``parent_text`` only when explicitly requested."""
    doc = db.get(KnowledgeDocumentRecord, document_id)
    if doc is None or doc.status != 'active':
        raise NotFound('Document not found')
    access.readable_base(db, doc.kb_id, tenant_id, user_id)
    if doc.current_version_id is None:
        return [], 0
    query = select(KnowledgeChunkRecord).where(
        KnowledgeChunkRecord.version_id == doc.current_version_id,
        _chunk_type_filter(tuple(chunk_types)))
    total = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()
    rows = db.scalars(query.order_by(KnowledgeChunkRecord.ordinal).offset(max(0, offset))
                      .limit(max(1, min(limit, 100)))).all()
    return list(rows), total


def delete_chunk(db: Session, tenant_id: UUID, user_id: UUID, chunk_id: UUID
                 ) -> tuple[KnowledgeBaseRecord, list[str]]:
    """Delete one chunk (and its revisions); the caller removes the returned index ids after commit."""
    kb, _, _, chunk = loaded_chunk(db, tenant_id, user_id, chunk_id, write=True)
    ids = _index_ids(chunk)
    db.execute(KnowledgeChunkRevisionRecord.__table__.delete().where(
        KnowledgeChunkRevisionRecord.chunk_id == chunk.id))
    db.delete(chunk)
    from .graph.build import schedule_after_change
    schedule_after_change(db, kb, user_id, message='文档分段已删除，正在按最新内容重建图谱')
    return kb, ids


def delete_document_chunks(db: Session, tenant_id: UUID, user_id: UUID, document_id: UUID
                           ) -> tuple[KnowledgeBaseRecord, list[str], int]:
    """Delete every chunk of every version of a document and reset its counts."""
    doc = db.get(KnowledgeDocumentRecord, document_id)
    if doc is None or doc.status != 'active':
        raise NotFound('Document not found')
    kb = access.maintainable_base(db, doc.kb_id, tenant_id, user_id)
    version_ids = list(db.scalars(select(KnowledgeDocumentVersionRecord.id).where(
        KnowledgeDocumentVersionRecord.document_id == doc.id)))
    if not version_ids:
        return kb, [], 0
    chunks = list(db.scalars(select(KnowledgeChunkRecord).where(
        KnowledgeChunkRecord.version_id.in_(version_ids))))
    ids: list[str] = []
    for chunk in chunks:
        ids.extend(_index_ids(chunk))
    ids = list(dict.fromkeys(ids))
    db.execute(KnowledgeChunkRevisionRecord.__table__.delete().where(
        KnowledgeChunkRevisionRecord.knowledge_id == doc.id))
    db.execute(KnowledgeChunkRecord.__table__.delete().where(
        KnowledgeChunkRecord.version_id.in_(version_ids)))
    for version in db.scalars(select(KnowledgeDocumentVersionRecord).where(
            KnowledgeDocumentVersionRecord.id.in_(version_ids))):
        version.chunk_count = version.indexed_count = 0
        version.updated_at = utc_now()
    if chunks:
        from .graph.build import schedule_after_change
        schedule_after_change(db, kb, user_id, message='文档分段已清空，正在按最新内容重建图谱')
    return kb, ids, len(chunks)


def _rebuild_parent_content(db: Session, chunk: KnowledgeChunkRecord) -> None:
    """Overlay edited child ranges on the immutable parent body in reverse offset order."""
    if chunk.parent_id is None:
        return
    parent = db.get(KnowledgeChunkRecord, chunk.parent_id)
    if parent is None:
        return
    children = list(db.scalars(select(KnowledgeChunkRecord).where(
        KnowledgeChunkRecord.parent_id == parent.id, KnowledgeChunkRecord.content_revision > 0)))
    base = parent.source_content or parent.content
    parent.source_content = base
    chars = list(base)
    replacements: list[tuple[int, int, str, int]] = []
    for child in children:
        start, end = child.char_start - parent.char_start, child.char_end - parent.char_start
        if 0 <= start <= end <= len(chars):
            replacements.append((start, end, child.content, child.content_revision))
    # A newer child edit wins an overlapping range; conflicting accepted bodies are appended, never dropped.
    replacements.sort(key=lambda item: item[3], reverse=True)
    selected: list[tuple[int, int, str, int]] = []
    conflicts: list[str] = []
    for candidate in replacements:
        if any(candidate[0] < other[1] and candidate[1] > other[0] for other in selected):
            conflicts.append(candidate[2])
        else:
            selected.append(candidate)
    for start, end, content, _ in sorted(selected, key=lambda item: item[0], reverse=True):
        chars[start:end] = content
    parent.content = ''.join(chars) + ''.join(f'\n\n{body}' for body in conflicts)
    parent.content_hash = text_hash(parent.content)


def update_chunk(db: Session, tenant_id: UUID, user_id: UUID, chunk_id: UUID, *, content: str | None = None,
                 is_enabled: bool | None = None, expected_revision: int | None = None,
                 edit_source: str = 'user') -> tuple[KnowledgeBaseRecord, KnowledgeDocumentRecord,
                                                     KnowledgeChunkRecord, list[str]]:
    """Apply one user edit and return stale question row ids that the caller must remove from the index."""
    kb, doc, _, chunk = loaded_chunk(db, tenant_id, user_id, chunk_id, write=True)
    if _chunk_type(db, chunk) != 'text':
        raise Conflict('Only text chunks can be edited')
    if expected_revision is not None and expected_revision != chunk.content_revision:
        raise Conflict('Chunk was modified by another user; refresh and retry')
    new_content = chunk.content if content is None else content.strip()
    if content is not None:
        if not new_content:
            raise ValueError('chunk content cannot be empty')
        if len(new_content.encode('utf-8')) > MAX_EDITABLE_CHUNK_BYTES:
            raise ValueError(f'chunk content exceeds {MAX_EDITABLE_CHUNK_BYTES} bytes')
    new_enabled = chunk.is_enabled if is_enabled is None else bool(is_enabled)
    stale_questions: list[str] = []
    if new_content == chunk.content and new_enabled == chunk.is_enabled:
        if chunk.index_status != 'failed':
            return kb, doc, chunk, stale_questions
        chunk.index_status = 'processing'
        return kb, doc, chunk, stale_questions

    old_revision = chunk.content_revision
    now = utc_now()
    db.add(KnowledgeChunkRevisionRecord(
        id=new_id(), tenant_id=kb.tenant_id, kb_id=kb.id, knowledge_id=doc.id, chunk_id=chunk.id,
        revision=old_revision, content=chunk.content, is_enabled=chunk.is_enabled,
        editor_id=chunk.last_editor_id, edit_source=edit_source, edited_at=now, created_at=now))
    if not chunk.source_content:
        chunk.source_content = chunk.content
    body_changed = new_content != chunk.content
    chunk.content = new_content
    chunk.content_hash = text_hash(new_content)
    chunk.is_enabled = new_enabled
    chunk.content_revision = old_revision + 1
    chunk.last_editor_id = str(user_id)
    chunk.index_status = 'processing'
    if body_changed:
        _rebuild_parent_content(db, chunk)
        stale_questions = [f'q:{chunk.id}:{item["id"]}' for item in question_records(chunk)]
    from .graph.build import schedule_after_change
    schedule_after_change(db, kb, user_id, message='文档分段已修改，正在按最新内容重建图谱')
    return kb, doc, chunk, stale_questions


def revert_chunk(db: Session, tenant_id: UUID, user_id: UUID, chunk_id: UUID, revision: int,
                 expected_revision: int | None = None) -> tuple[KnowledgeBaseRecord, KnowledgeDocumentRecord,
                                                                 KnowledgeChunkRecord, list[str]]:
    _, _, _, chunk = loaded_chunk(db, tenant_id, user_id, chunk_id, write=True)
    old = db.scalar(select(KnowledgeChunkRevisionRecord).where(
        KnowledgeChunkRevisionRecord.chunk_id == chunk.id,
        KnowledgeChunkRevisionRecord.revision == revision))
    if old is None:
        raise NotFound('Chunk revision not found')
    return update_chunk(db, tenant_id, user_id, chunk.id, content=old.content, is_enabled=old.is_enabled,
                        expected_revision=expected_revision, edit_source='rollback')


def _normalize_question(value: Any) -> str:
    return str(value or '').strip()


def upsert_question(db: Session, tenant_id: UUID, user_id: UUID, chunk_id: UUID, question: str,
                    question_id: str | None = None) -> tuple[KnowledgeBaseRecord, KnowledgeDocumentRecord,
                                                              KnowledgeChunkRecord, dict[str, Any]]:
    kb, doc, _, chunk = loaded_chunk(db, tenant_id, user_id, chunk_id, write=True)
    text = _normalize_question(question)
    if not text:
        raise ValueError('question cannot be empty')
    items = question_records(chunk)
    wanted = (question_id or '').strip() or new_id().hex
    record = {'id': wanted, 'question': text, 'content_revision': chunk.content_revision}
    for index, item in enumerate(items):
        if item['id'] == wanted:
            items[index] = record
            break
    else:
        if question_id:
            raise ValueError('question not found')
        items.append(record)
    chunk.questions = items
    return kb, doc, chunk, record


def delete_question(db: Session, tenant_id: UUID, user_id: UUID, chunk_id: UUID, question_id: str
                    ) -> tuple[KnowledgeChunkRecord, str]:
    _, _, _, chunk = loaded_chunk(db, tenant_id, user_id, chunk_id, write=True)
    items = question_records(chunk)
    remaining = [item for item in items if item['id'] != question_id]
    if len(remaining) == len(items):
        raise ValueError(f'question with ID {question_id} not found')
    chunk.questions = remaining
    return chunk, f'q:{chunk.id}:{question_id}'


def _index_ids(chunk: KnowledgeChunkRecord, stale_questions: Iterable[str] = ()) -> list[str]:
    return list(dict.fromkeys([str(chunk.id), *stale_questions,
                               *(f'q:{chunk.id}:{item["id"]}' for item in question_records(chunk))]))


async def sync_chunk_index(db: Session, kb: KnowledgeBaseRecord, chunk: KnowledgeChunkRecord,
                           stale_questions: Sequence[str] = ()) -> int | None:
    """Delete and rewrite the chunk row and its generated-question rows; return the observed dimension."""
    index = stores.vector_index_for(db, kb)
    use_vectors = bool(kb.indexing.get('vector')) and kb.embedding_model_id is not None
    keyword = bool(kb.indexing.get('keyword'))
    dimension = kb.embedding_dimension
    collection = collection_name(str(kb.id))
    try:
        await index.delete_ids(collection, _index_ids(chunk, stale_questions))
        if not chunk.indexed or not chunk.is_enabled:
            return dimension
        questions = [item['question'] for item in question_records(chunk)]
        texts = [chunk.content, *questions]
        vectors: list[list[float] | None] = [None] * len(texts)
        if use_vectors:
            client = embedding.embedder(_factory(db), kb.tenant_id, kb.created_by,
                                        kb.embedding_model_id, 'knowledge.embedding')
            try:
                vectors = await client.embed(texts)
            finally:
                await client.close()
            if len(vectors) != len(texts) or not vectors[0]:
                raise RuntimeError('embedding response does not match the chunk')
            if dimension is not None and len(vectors[0]) != dimension:
                raise ValueError(f'embedding size {len(vectors[0])} differs from the base ({dimension})')
            dimension = len(vectors[0])
        rows = [IndexRow(str(chunk.id), str(kb.id), str(chunk.version_id),
                         tokenize(chunk.content) if keyword else '', vectors[0])]
        rows.extend(IndexRow(f'q:{chunk.id}:{item["id"]}', str(kb.id), str(chunk.version_id),
                             tokenize(item['question']) if keyword else '', vector)
                    for item, vector in zip(question_records(chunk), vectors[1:]))
        await index.upsert(collection, rows, dimension=dimension if use_vectors else None)
        return dimension
    finally:
        await index.close()


async def delete_question_index(db: Session, kb: KnowledgeBaseRecord, source_id: str) -> None:
    index = stores.vector_index_for(db, kb)
    try:
        await index.delete_ids(collection_name(str(kb.id)), [source_id])
    finally:
        await index.close()


async def delete_index_ids(db: Session, kb: KnowledgeBaseRecord, ids: Iterable[str]) -> None:
    """Remove chunk and generated-question rows from the base's vector store (best effort)."""
    wanted = list(dict.fromkeys(str(item) for item in ids))
    if not wanted:
        return
    index = stores.vector_index_for(db, kb)
    try:
        await index.delete_ids(collection_name(str(kb.id)), wanted)
    finally:
        await index.close()


async def regenerate_questions(db: Session, tenant_id: UUID, user_id: UUID, chunk_id: UUID
                               ) -> tuple[KnowledgeBaseRecord, KnowledgeChunkRecord, list[dict[str, Any]],
                                          list[str]]:
    """Regenerate all questions of one chunk with the configured question model."""
    kb, _, _, chunk = loaded_chunk(db, tenant_id, user_id, chunk_id, write=True)
    config = (kb.settings or {}).get('question_generation_config') or {}
    model_id = models_of(kb.settings)['questions']
    if model_id is None:
        raise ValueError('question generation model is not configured')
    count = max(1, min(int(config.get('question_count') or 3), prompts.MAX_QUESTIONS))
    instructions = str(config.get('custom_instructions') or '')
    old_ids = [f'q:{chunk.id}:{item["id"]}' for item in question_records(chunk)]
    factory = _factory(db)
    reply = await llm.complete(factory, kb.tenant_id, kb.created_by, model_id, 'knowledge.question_generation',
                               prompts.questions_system(count, instructions),
                               prompts.questions_message([chunk.content]), 1500)
    parsed = prompts.parse_questions(reply, 1, count)[0]
    items = [{'id': new_id().hex, 'question': question, 'content_revision': chunk.content_revision}
             for question in parsed]
    chunk.questions = items
    return kb, chunk, items, old_ids


def _factory(db: Session):
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=db.get_bind(), expire_on_commit=False, autoflush=False)

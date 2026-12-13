"""Content-addressed extraction batches for Microsoft GraphRAG.

A batch is the smallest retry and cache unit. Its key contains only member chunk content hashes and an extraction
fingerprint, so re-uploading unchanged text reuses the result even when version and chunk ids change. The result file
is written before the database row; a crash between those steps leaves an orphan file that the next build treats as a
cache miss.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import os
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from nexus_core.platform import new_id, utc_now
from nexus_platform.configuration import knowledge_settings
from nexus_platform.persistence.models import GraphBatchCacheRecord, GraphBuildBatchRecord

BATCH_FORMAT = 1
EXTRACTION_PROMPT_VERSION = 'nexus-graphrag-extract-v1'


@dataclass(frozen=True)
class BatchPlan:
    """One deterministic slice of a document version."""

    record_id: UUID
    batch_no: int
    batch_key: str
    chunk_ids: tuple[str, ...]
    content_hashes: tuple[str, ...]
    state: str = 'pending'


@dataclass(frozen=True)
class PlannedBatch:
    """A batch before its build row exists."""

    batch_no: int
    batch_key: str
    chunk_ids: tuple[str, ...]
    content_hashes: tuple[str, ...]


def _graphrag_version() -> str:
    try:
        return version('graphrag')
    except PackageNotFoundError:
        return 'unavailable'


def extraction_fingerprint(config: Any) -> str:
    """Hash every configured input that can change GraphRAG entity/relationship extraction."""
    payload = {
        'format': BATCH_FORMAT,
        'prompt': EXTRACTION_PROMPT_VERSION,
        'graphrag': _graphrag_version(),
        'mode': config.mode,
        'model_id': str(config.model_id),
        'schema': config.schema.fingerprint(),
        'language': config.language,
        'max_tokens': config.max_tokens,
        'reasoning_effort': config.reasoning_effort,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def batch_key(content_hashes: Sequence[str], fingerprint: str) -> str:
    """Return the content-addressed key of one atomic batch."""
    payload = {
        'format': BATCH_FORMAT,
        'chunks': sorted(content_hashes),
        'extraction': fingerprint,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def plan_batches(rows: Sequence[tuple[str, str, int, str]], batch_size: int,
                 fingerprint: str) -> list[PlannedBatch]:
    """Group chunks by document version, then split each version by ordinal order.

    ``rows`` is ``(chunk_id, version_id, ordinal, content_hash)``. Callers pass only non-empty parent chunks in the
    database's version/ordinal order. Grouping by version prevents adding or removing a document from changing
    another document's batches.
    """
    if batch_size < 1:
        raise ValueError('graph batch size must be positive')
    grouped: dict[str, list[tuple[str, int, str]]] = {}
    for chunk_id, version_id, ordinal, content_hash in rows:
        grouped.setdefault(version_id, []).append((chunk_id, ordinal, content_hash))
    planned: list[PlannedBatch] = []
    for items in grouped.values():
        items.sort(key=lambda item: (item[1], item[0]))
        for offset in range(0, len(items), batch_size):
            members = items[offset:offset + batch_size]
            hashes = tuple(member[2] for member in members)
            planned.append(PlannedBatch(
                batch_no=len(planned), batch_key=batch_key(hashes, fingerprint),
                chunk_ids=tuple(member[0] for member in members), content_hashes=hashes,
            ))
    return planned


def ensure_build_batches(factory: sessionmaker[Session], build_id: UUID,
                         planned: Sequence[PlannedBatch]) -> list[BatchPlan]:
    """Create or resume the batch rows of one build, resetting only retryable states."""
    now = utc_now()
    with factory() as db, db.begin():
        existing = list(db.scalars(select(GraphBuildBatchRecord).where(
            GraphBuildBatchRecord.build_id == build_id).order_by(GraphBuildBatchRecord.batch_no)))
        matches = (len(existing) == len(planned)
                   and all(row.batch_no == item.batch_no and row.batch_key == item.batch_key
                           for row, item in zip(existing, planned, strict=True)))
        if existing and not matches:
            for row in existing:
                db.delete(row)
            db.flush()
            existing = []
        if not existing:
            existing = [GraphBuildBatchRecord(
                id=new_id(), build_id=build_id, batch_no=item.batch_no, batch_key=item.batch_key,
                state='pending', item_count=len(item.chunk_ids), chunk_ids=list(item.chunk_ids), attempts=0,
                created_at=now, updated_at=now,
            ) for item in planned]
            db.add_all(existing)
            db.flush()
        else:
            for row, item in zip(existing, planned, strict=True):
                row.item_count, row.chunk_ids, row.updated_at = len(item.chunk_ids), list(item.chunk_ids), now
                if row.state in ('running', 'failed'):
                    row.state, row.error_code, row.error_message = 'pending', None, None
                    row.started_at = row.finished_at = None
        return [BatchPlan(row.id, row.batch_no, row.batch_key, tuple(row.chunk_ids),
                          tuple(planned[index].content_hashes), row.state)
                for index, row in enumerate(existing)]


def mark_batch(factory: sessionmaker[Session], record_id: UUID, state: str, *,
               error_code: str | None = None, error_message: str | None = None) -> None:
    """Persist one batch transition; ``running`` increments the visible attempt count."""
    now = utc_now()
    with factory() as db, db.begin():
        row = db.get(GraphBuildBatchRecord, record_id)
        if row is None:
            return
        row.state, row.updated_at = state, now
        if state == 'running':
            row.attempts += 1
            row.started_at, row.finished_at = now, None
            row.error_code = row.error_message = None
        elif state == 'done':
            row.finished_at = now
            row.error_code = row.error_message = None
        elif state == 'failed':
            row.finished_at = now
            row.error_code, row.error_message = error_code, (error_message or '')[:1000]


def cache_root() -> Path:
    return knowledge_settings().data_dir.resolve() / 'graphrag_batches'


def _temporary_path(path: Path) -> Path:
    """A short sibling name; Windows MAX_PATH leaves little room under the cache hierarchy."""
    return path.with_name(f'.tmp-{new_id().hex[:12]}')


class BatchCache:
    """Read and write compressed batch results under one tenant/knowledge-base namespace."""

    def __init__(self, factory: sessionmaker[Session], tenant_id: UUID, kb_id: UUID, root: Path | None = None):
        self.factory = factory
        self.tenant_id = tenant_id
        self.kb_id = kb_id
        self.root = (root or cache_root()).resolve()

    def _base(self) -> Path:
        return self.root / str(self.tenant_id) / str(self.kb_id)

    def _file(self, key: str, digest: str) -> Path:
        if len(key) != 64 or any(char not in '0123456789abcdef' for char in key):
            raise ValueError('invalid graph batch cache key')
        return self._base() / key[:2] / f'{key}-{digest[:16]}.json.gz'

    def _resolve(self, ref: str) -> Path | None:
        path = (self.root / ref).resolve()
        try:
            path.relative_to(self.root)
        except ValueError:
            return None
        return path

    async def load(self, key: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self._load, key)

    def _load(self, key: str) -> dict[str, Any] | None:
        with self.factory() as db:
            row = db.scalar(select(GraphBatchCacheRecord).where(
                GraphBatchCacheRecord.tenant_id == self.tenant_id,
                GraphBatchCacheRecord.kb_id == self.kb_id,
                GraphBatchCacheRecord.batch_key == key))
            if row is None:
                return None
            path = self._resolve(row.result_ref)
            try:
                data = path.read_bytes() if path is not None else b''
                if path is None or hashlib.sha256(data).hexdigest() != row.result_sha256:
                    raise ValueError('graph batch cache file mismatch')
                payload = json.loads(gzip.decompress(data))
                if not isinstance(payload, dict) or payload.get('format') != BATCH_FORMAT:
                    raise ValueError('graph batch cache format mismatch')
            except (OSError, EOFError, ValueError, json.JSONDecodeError):
                db.delete(row)
                db.commit()
                if path is not None:
                    path.unlink(missing_ok=True)
                return None
            row.last_used_at = utc_now()
            db.commit()
            return payload

    async def save(self, key: str, items: list[dict[str, Any]], *, prompt_tokens: int = 0,
                   completion_tokens: int = 0) -> None:
        await asyncio.to_thread(self._save, key, items, prompt_tokens, completion_tokens)

    def _save(self, key: str, items: list[dict[str, Any]], prompt_tokens: int, completion_tokens: int) -> None:
        payload = {'format': BATCH_FORMAT, 'items': items}
        data = gzip.compress(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode(), mtime=0)
        digest = hashlib.sha256(data).hexdigest()
        path = self._file(key, digest)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = _temporary_path(path)
        try:
            temporary.write_bytes(data)
            os.chmod(temporary, 0o600)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        ref = str(path.relative_to(self.root))
        now = utc_now()
        try:
            with self.factory() as db, db.begin():
                db.add(GraphBatchCacheRecord(
                    id=new_id(), tenant_id=self.tenant_id, kb_id=self.kb_id, batch_key=key, result_ref=ref,
                    result_sha256=digest, result_size=len(data), item_count=len(items),
                    prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                    created_at=now, last_used_at=now,
                ))
        except IntegrityError:
            with self.factory() as db:
                existing = db.scalar(select(GraphBatchCacheRecord.result_ref).where(
                    GraphBatchCacheRecord.tenant_id == self.tenant_id,
                    GraphBatchCacheRecord.kb_id == self.kb_id,
                    GraphBatchCacheRecord.batch_key == key))
            if existing != ref:
                path.unlink(missing_ok=True)

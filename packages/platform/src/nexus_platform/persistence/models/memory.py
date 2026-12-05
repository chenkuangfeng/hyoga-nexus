"""SQLAlchemy memory mappings; domain-owned tables with their existing columns and constraints.

Storage layers (memory design 9.2): drafts are candidates and never retrieved; entries and their
immutable versions are the published facts; `memory_fts` is a derived SQLite keyword index that is
kept in the same transaction as publication and can be rebuilt from `memory_versions.tokens`.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (JSON, Boolean, CheckConstraint, DDL, DateTime, ForeignKey, Index, Integer, String, Text,
                        UniqueConstraint, Uuid, event, text, true)
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base

#: Keyword index for SQLite. Contentless: text lives in `memory_versions.tokens`, joined by `search_id`.
#: `contentless_delete` allows deleting a version's row when it is superseded (SQLite >= 3.43).
MEMORY_FTS_DDL = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5("
    "tokens, content='', contentless_delete=1, tokenize='unicode61')"
)


class WorkingCheckpointRecord(Base):
    __tablename__ = 'session_checkpoints'
    session_id: Mapped[UUID] = mapped_column(ForeignKey('sessions.id', ondelete='CASCADE'), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    source_run_id: Mapped[UUID] = mapped_column(ForeignKey('runs.id', ondelete='CASCADE'), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MemoryDraftRecord(Base):
    __tablename__ = 'memory_drafts'
    __table_args__ = (Index('ix_memory_drafts_fingerprint', 'tenant_id', 'fingerprint'),)
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    source_run_id: Mapped[UUID | None] = mapped_column(ForeignKey('runs.id', ondelete='CASCADE'), nullable=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    scope: Mapped[str] = mapped_column(String(255), nullable=False)
    diff: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='pending_review')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    origin: Mapped[str] = mapped_column(String(16), nullable=False, default='foreground', server_default='foreground')
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    base_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_message_ids: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    # Extraction metadata and review hints (openspec 2026-11-06-memory-evolution stage 1). All optional.
    topic: Mapped[str | None] = mapped_column(String(160), nullable=True)
    fact_identity: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    intent: Mapped[str] = mapped_column(String(16), nullable=False, default='add', server_default='add')
    importance: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence: Mapped[str | None] = mapped_column(String(8), nullable=True)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: `[{message_id, sequence, quote}]`: the user's words the draft was taken from.
    evidence: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    #: Review hints with fixed keys (`conflict`, `similar`); never change what is published.
    annotations: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    #: Entry an edit draft updates (no foreign key: archived entries keep their id, and review re-checks it).
    target_entry_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)


class MemoryEntryRecord(Base):
    """Private published memory/SOP identity, separate from knowledge documents and drafts."""
    __tablename__ = 'memory_entries'
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id'), nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey('users.id'), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    project: Mapped[str] = mapped_column(String(160), nullable=False, default='')
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default='1')
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Subject label; entries with the same normalized topic are one subject (an addition becomes an edit).
    topic: Mapped[str] = mapped_column(String(160), nullable=False, default='', server_default='')
    fact_identity: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    #: 1 (trivial) to 5 (essential); orders the index and eviction.
    importance: Mapped[int] = mapped_column(Integer, nullable=False, default=3, server_default='3')
    #: Usage statistics (stage 2): bumped by model reads, search hits and resident injection. Order the
    #: index and automatic eviction; never shown to the model.
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    use_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')


class MemoryVersionRecord(Base):
    """Immutable reviewed content and original Run provenance; rollback creates another version."""
    __tablename__ = 'memory_versions'
    __table_args__ = (Index('uq_memory_versions_search_id', 'search_id', unique=True),)
    entry_id: Mapped[UUID] = mapped_column(ForeignKey('memory_entries.id'), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source_run_id: Mapped[UUID | None] = mapped_column(ForeignKey('runs.id'), nullable=True)
    source_draft_id: Mapped[UUID] = mapped_column(ForeignKey('memory_drafts.id'), nullable=False)
    reviewed_by: Mapped[UUID] = mapped_column(ForeignKey('users.id'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tokens: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Stable integer key used as the FTS rowid. An explicit column is used because SQLite may renumber
    #: implicit rowids (for example on VACUUM), which would silently misalign the keyword index.
    search_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_message_ids: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)


class MemoryTombstoneRecord(Base):
    """Content the owner rejected; the same fingerprint is not proposed again.

    `topic` names the rejected subject so the extractor can be told not to re-derive it in other words
    (openspec 2026-11-06-memory-evolution A7); only the label is kept, never the rejected text.
    """
    __tablename__ = 'memory_tombstones'
    __table_args__ = (Index('ix_memory_tombstones_owner_created', 'tenant_id', 'owner_user_id', 'created_at'),)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), primary_key=True)
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    topic: Mapped[str] = mapped_column(String(160), nullable=False, default='', server_default='')


class ContextSummaryRecord(Base):
    """Append-only summary cutpoint tied to original stored messages and source authorization.

    Each compaction inserts a row whose `supersedes_id` names the summary it replaces; rows are never
    updated. The effective summary is the one with the largest `through_sequence` that nothing supersedes.
    `source_run_id` is the Run that produced the summary.
    """
    __tablename__ = 'context_summaries'
    __table_args__ = (Index('ix_context_summaries_session_through', 'session_id', 'through_sequence'),)
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    session_id: Mapped[UUID] = mapped_column(ForeignKey('sessions.id'), nullable=False)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id'), nullable=False)
    source_run_id: Mapped[UUID] = mapped_column(ForeignKey('runs.id'), nullable=False)
    through_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    summary_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default='{}')
    supersedes_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


#: `contentless_delete` needs SQLite 3.43; older builds or drivers without FTS5 keep the LIKE fallback.
FTS_MIN_SQLITE = (3, 43, 0)
_FTS_PROBE = "CREATE VIRTUAL TABLE temp.memory_fts_probe USING fts5(x, tokenize='unicode61')"


def keyword_index_supported(connection) -> bool:
    """True when this SQLite build can create the contentless FTS5 table (version and module probe)."""
    if sqlite3.sqlite_version_info < FTS_MIN_SQLITE:
        return False
    try:
        connection.exec_driver_sql(_FTS_PROBE)
        connection.exec_driver_sql('DROP TABLE temp.memory_fts_probe')
    except Exception:  # driver built without FTS5: the search path falls back to LIKE
        return False
    return True


# Create the keyword index whenever the schema is created on SQLite (tests and local installs use
# `create_all`; deployed databases get it from the migration). PostgreSQL skips this statement.
event.listen(Base.metadata, 'after_create', DDL(MEMORY_FTS_DDL).execute_if(
    dialect='sqlite', callable_=lambda ddl, target, connection, **kw: keyword_index_supported(connection)))


class SessionMemorySnapshotRecord(Base):
    """The owner's published-memory index frozen for one session (openspec 2026-11-01-memory-optimization, stage 2).

    One row per session, created by the session's first Run and reused by later Runs so the system prefix
    stays byte-stable. `version_key` fingerprints the owner's published entries at creation time; it lets
    the API report that the snapshot is older than the current memory, but never triggers a refresh by itself.
    Deleting the row (explicit refresh) makes the next Run build a new snapshot.
    """
    __tablename__ = 'session_memory_snapshots'
    session_id: Mapped[UUID] = mapped_column(ForeignKey('sessions.id', ondelete='CASCADE'), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    index_text: Mapped[str] = mapped_column(Text, nullable=False)
    version_key: Mapped[str] = mapped_column(String(64), nullable=False)
    #: `[{id, title, kind, version}]` of the profile entries whose bodies the snapshot carries (stage 2).
    #: Reported in a `memory.used` event by every Run that injects the snapshot. NULL for older snapshots.
    resident_entries: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    context_schema_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default='0')
    #: NULL identifies legacy snapshots that must be rebuilt before model injection.
    context_dependencies: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MemoryCaptureSettingsRecord(Base):
    """Owner's automatic-capture switch and capture model (openspec 2026-11-01-memory-optimization, stage 3).

    Off by default. Enabling requires a memory model profile; the model is authorized on every extraction.
    """
    __tablename__ = 'memory_capture_settings'
    __table_args__ = (CheckConstraint("capacity_policy IN ('reject','evict_auto')", name='ck_memory_capture_settings_capacity'),)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), primary_key=True)
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text('0'))
    model_profile_version_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    capacity_policy: Mapped[str] = mapped_column(String(16), nullable=False, default='reject', server_default='reject')
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: The member's own long-term memory switch (openspec 2026-11-05-memory-switches). Independent of
    #: `enabled`, which only controls automatic capture. A missing row means memory is on.
    memory_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())


class MemorySpaceSettingsRecord(Base):
    """Space-wide long-term memory switch and write mode (openspec 2026-11-05-memory-switches).

    A missing row means memory is on with `write_mode='auto'`, so spaces created before the switches keep
    their behavior. `explicit` keeps model-proposed drafts but never queues automatic capture.
    """
    __tablename__ = 'memory_space_settings'
    __table_args__ = (CheckConstraint("write_mode IN ('explicit','auto')", name='ck_memory_space_settings_write_mode'),)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    write_mode: Mapped[str] = mapped_column(String(16), nullable=False, default='auto', server_default='auto')
    updated_by: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: Space rules added to every extraction prompt as fenced data (stage 2, B6); at most 1000 characters.
    extract_instructions: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    #: Embedding model for semantic memory recall (stage 5, D2); NULL means keyword search only.
    embedding_model_version_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    #: Conversations a subject must come up in before it is proposed as an interest (stage 6, D4; 2-10).
    interest_threshold: Mapped[int] = mapped_column(Integer, nullable=False, default=3, server_default='3')
    #: Registered external memory provider used in this space (stage 6, D6); NULL means built-in only.
    memory_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)


class MemoryEmbeddingRecord(Base):
    """Vector of one published version under one embedding model (openspec 2026-11-06-memory-evolution D2).

    Derived data: rebuilt by the worker for current versions; vectors of older versions or of another
    model are ignored at query time. Compared in process against the owner's own vectors (decision 5).
    """
    __tablename__ = 'memory_embeddings'
    __table_args__ = (Index('ix_memory_embeddings_owner_model', 'tenant_id', 'owner_user_id', 'model_version_id'),)
    entry_id: Mapped[UUID] = mapped_column(ForeignKey('memory_entries.id', ondelete='CASCADE'), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    model_version_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    dims: Mapped[int] = mapped_column(Integer, nullable=False)
    vector: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MemoryTopicStatRecord(Base):
    """How often one person brought up a subject (openspec 2026-11-06-memory-evolution D4; WeKnora `MemoryTopicStat`).

    `hits` counts distinct conversations (`session_ids`, at most 50 kept). Reaching the space threshold
    proposes an `interest` draft once (`promoted_at`); the owner still decides whether it is published.
    """
    __tablename__ = 'memory_topic_stats'
    __table_args__ = (UniqueConstraint('tenant_id', 'owner_user_id', 'normalized_key', name='uq_memory_topic_stats_key'),)
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    normalized_key: Mapped[str] = mapped_column(String(160), nullable=False)
    topic: Mapped[str] = mapped_column(String(160), nullable=False)
    aliases: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    session_ids: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    hits: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    promoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MemoryConsolidationStateRecord(Base):
    """Consolidation schedule for one owner in one space (openspec 2026-11-06-memory-evolution stage 3).

    `last_run_at` gates the daily background pass, `last_forced_at` the one-per-minute requested pass;
    `requested_at` marks a requested pass waiting for a worker, and the lease keeps two workers from
    reviewing the same store at once.
    """
    __tablename__ = 'memory_consolidation_state'
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), primary_key=True)
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_forced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MemoryCaptureCursorRecord(Base):
    """Highest message sequence already turned into capture jobs for one session (the cursor of 4.1)."""
    __tablename__ = 'memory_capture_cursors'
    session_id: Mapped[UUID] = mapped_column(ForeignKey('sessions.id', ondelete='CASCADE'), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    last_processed_sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MemoryCaptureJobRecord(Base):
    """One extraction task. States: pending -> extracted -> stored -> completed; any step may fail.

    Each step commits with its effects (actions, drafts, cursor), so a crash resumes at the last committed
    step. `stored_count` makes draft creation idempotent: a restart continues after the drafts already made.
    """
    __tablename__ = 'memory_capture_jobs'
    __table_args__ = (
        Index('ix_memory_capture_jobs_owner_state', 'tenant_id', 'owner_user_id', 'state'),
        CheckConstraint("state IN ('pending','extracted','stored','completed','failed')",
                        name='ck_memory_capture_jobs_state'),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    session_id: Mapped[UUID] = mapped_column(ForeignKey('sessions.id', ondelete='CASCADE'), nullable=False)
    source_run_id: Mapped[UUID] = mapped_column(ForeignKey('runs.id', ondelete='CASCADE'), nullable=False)
    from_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    through_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default='pending')
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
    actions: Mapped[list[Any] | None] = mapped_column(JSON)
    stored_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Token usage reported by the extraction call (stage 5, D7): `{input_tokens, output_tokens, cached_tokens}`.
    usage: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class MemoryDocAffinityRecord(Base):
    """How often one person's answers cited a knowledge document (openspec 2026-11-06-memory-evolution D5).

    Counted when a completed Run cites the document. Searches the same person makes later give documents with
    ``hits >= 2`` a small, capped score boost (see ``memory/doc_affinity.py``). The row holds no text; a deleted
    or no longer readable document simply stops being boosted.
    """
    __tablename__ = 'memory_doc_affinity'
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), primary_key=True)
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    document_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    hits: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    last_cited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ContextCompactionStateRecord(Base):
    """CAS-versioned recovery/probe state scoped to a session and model-policy fingerprint."""
    __tablename__ = 'context_compaction_states'
    session_id: Mapped[UUID] = mapped_column(ForeignKey('sessions.id', ondelete='CASCADE'), primary_key=True)
    scope_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    state: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

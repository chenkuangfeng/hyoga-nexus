"""Append-only context summary chain (openspec 2026-11-01-context-token-performance, P11).

Rows are inserted, never updated. A new summary names the one it replaces in `supersedes_id`, and
the effective summary is the row with the largest `through_sequence` that no row supersedes. The cut
point only moves forward: a summary that does not extend the current one is not written.
"""
from __future__ import annotations
from uuid import UUID

from sqlalchemy import select, or_
from sqlalchemy.orm import Session

from nexus_core.platform import new_id, utc_now
from nexus_platform.persistence.models import ContextSummaryRecord

#: Storage rejects oversized summaries; source history must never be replaced with silently cut text.
MAX_SUMMARY_CHARS = 128000


def _superseded(session_id: UUID):
    """Subquery of identifiers replaced by a later row. NULLs are excluded so NOT IN stays well-defined."""
    return select(ContextSummaryRecord.supersedes_id).where(
        ContextSummaryRecord.session_id == session_id, ContextSummaryRecord.supersedes_id.is_not(None))


def effective_summary(db: Session, session_id: UUID) -> ContextSummaryRecord | None:
    """Return the unsuperseded row with the furthest cut point, or None when the session has no summary."""
    return db.scalar(
        select(ContextSummaryRecord)
        .where(ContextSummaryRecord.session_id == session_id,
               ContextSummaryRecord.id.not_in(_superseded(session_id)),
               or_(ContextSummaryRecord.summary_metadata['kind'].as_string().is_(None),
                   ContextSummaryRecord.summary_metadata['kind'].as_string() != 'degraded'))
        .order_by(ContextSummaryRecord.through_sequence.desc(), ContextSummaryRecord.created_at.desc())
        .limit(1))


def append_summary(db: Session, *, session_id: UUID, tenant_id: UUID, source_run_id: UUID,
                   through_sequence: int, content: str, max_chars: int = MAX_SUMMARY_CHARS, metadata: dict | None = None) -> ContextSummaryRecord | None:
    """Insert a summary that extends the effective cut point; return None when it does not move forward."""
    if not content.strip() or len(content) > max_chars:
        raise ValueError('summary_content_invalid')
    degraded = (metadata or {}).get('kind') == 'degraded'
    if degraded and not all((metadata or {}).get(key) for key in ('input_complete', 'user_evidence', 'persistent_sources')):
        raise ValueError('summary_checkpoint_incomplete')
    current = effective_handoff(db, session_id) if degraded else effective_summary(db, session_id)
    if current is not None and through_sequence <= current.through_sequence:
        return None
    record = ContextSummaryRecord(
        id=new_id(), session_id=session_id, tenant_id=tenant_id, source_run_id=source_run_id,
        through_sequence=through_sequence, content=content,
        supersedes_id=current.id if current is not None and not degraded else None,
        summary_metadata=metadata or {}, created_at=utc_now())
    db.add(record)
    return record


def effective_handoff(db: Session, session_id: UUID) -> ContextSummaryRecord | None:
    """Choose the furthest model summary or eligible degraded checkpoint; retain the good chain."""
    return db.scalar(select(ContextSummaryRecord).where(ContextSummaryRecord.session_id == session_id)
        .order_by(ContextSummaryRecord.through_sequence.desc(), ContextSummaryRecord.created_at.desc()).limit(1))

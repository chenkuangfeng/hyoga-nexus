"""Unified scheduling records for all background work outside Run execution."""
from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base


class BackgroundJobRecord(Base):
    """One durable, leased background job.

    Domain tables keep the business result and resumable stage. This row owns scheduling: lane admission,
    deduplication, retries, heartbeat, cancellation and the history shown to administrators.
    """

    __tablename__ = 'background_jobs'
    __table_args__ = (
        CheckConstraint("state IN ('pending','running','succeeded','failed','cancelled')",
                        name='ck_background_jobs_state'),
        CheckConstraint('attempts >= 0 AND max_attempts >= 1', name='ck_background_jobs_attempts'),
        Index('ix_background_jobs_due', 'state', 'lane', 'run_at', 'priority'),
        Index('ix_background_jobs_tenant_created', 'tenant_id', 'created_at'),
        Index('uq_background_jobs_active_dedupe', 'dedupe_key', unique=True,
              sqlite_where=text("state IN ('pending','running') AND dedupe_key IS NOT NULL"),
              postgresql_where=text("state IN ('pending','running') AND dedupe_key IS NOT NULL")),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey('tenants.id', ondelete='CASCADE'), nullable=True)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    lane: Mapped[str] = mapped_column(String(32), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100, server_default='100')
    dedupe_key: Mapped[str | None] = mapped_column(String(255))
    state: Mapped[str] = mapped_column(String(16), nullable=False, default='pending', server_default='pending')
    payload: Mapped[dict[str, Any]] = mapped_column(nullable=False, default=dict)
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=4, server_default='4')
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    cancellation_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resource_kind: Mapped[str | None] = mapped_column(String(64))
    resource_id: Mapped[str | None] = mapped_column(String(255))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


__all__ = ['BackgroundJobRecord']

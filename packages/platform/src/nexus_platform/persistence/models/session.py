"""SQLAlchemy session mappings; domain-owned tables with their existing columns and constraints."""
from __future__ import annotations
from datetime import datetime
from typing import Any
from uuid import UUID
from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column
from ..base import Base


class SessionRecord(Base):
    __tablename__ = "sessions"
    __table_args__ = (
        UniqueConstraint("id", "tenant_id", name="uq_sessions_id_tenant"),
        ForeignKeyConstraint(
            ["agent_id", "tenant_id"], ["agents.id", "agents.tenant_id"],
            ondelete="RESTRICT", name="fk_sessions_agent_tenant",
        ),
        Index("ix_sessions_tenant_updated", "tenant_id", "updated_at"),
        Index("ix_sessions_tenant_kind_updated", "tenant_id", "kind", "updated_at"),
        Index("uq_sessions_owner_workspace_dir", "tenant_id", "owner_user_id", "workspace_dir_name", unique=True),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    agent_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    runtime_type: Mapped[str] = mapped_column(String(48), nullable=False)
    #: ``chat`` (ordinary conversation) or ``automation`` (hidden from normal session lists).
    kind: Mapped[str] = mapped_column(String(24), nullable=False, default="chat", server_default="chat")
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    #: Stable filesystem directory name under ``.../sessions/`` (openspec 2026-12-08-workspace-agent-layout).
    workspace_dir_name: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Session state snapshot (data only). `watermark` increases on every successful save and is the
    # optimistic-concurrency token; `snapshot_version` gates how `snapshot` is decoded.
    watermark: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    snapshot_version: Mapped[int | None] = mapped_column(Integer)
    snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class ConversationPreparationRecord(Base):
    """Short-lived static Run preparation shared by API and Worker processes."""

    __tablename__ = "conversation_preparation"
    __table_args__ = (Index("ix_conversation_preparation_expires", "expires_at"),)

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    agent_id: Mapped[UUID] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    session_id: Mapped[UUID | None] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"))
    prepared_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class MessageRecord(Base):
    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("session_id", "sequence", name="uq_messages_session_sequence"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    session_id: Mapped[UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False)
    run_id: Mapped[UUID | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(24), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    runtime_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RuntimeSessionBindingRecord(Base):
    __tablename__ = "runtime_session_bindings"
    __table_args__ = (
        UniqueConstraint("session_id", "runtime_type", "runtime_scope", name="uq_runtime_session_scope"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    session_id: Mapped[UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False)
    runtime_type: Mapped[str] = mapped_column(String(48), nullable=False)
    runtime_scope: Mapped[str] = mapped_column(String(255), nullable=False)
    external_session_id: Mapped[str] = mapped_column(String(512), nullable=False)
    recovery_capabilities: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

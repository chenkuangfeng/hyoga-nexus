"""SQLAlchemy model mappings; domain-owned tables without model version history."""
from __future__ import annotations
from datetime import datetime, timezone
from typing import Any
from uuid import UUID
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column
from ..base import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ModelProfileRecord(Base):
    __tablename__ = "model_profiles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_model_profiles_tenant_name"),
        UniqueConstraint("id", "tenant_id", name="uq_model_profiles_id_tenant"),
        ForeignKeyConstraint(
            ["credential_reference_id", "tenant_id"],
            ["credential_references.id", "credential_references.tenant_id"],
            ondelete="RESTRICT", name="fk_model_profiles_credential_tenant",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    # Capability type (chat, embedding, rerank, vision, speech); fixed for the profile's lifetime.
    model_type: Mapped[str] = mapped_column(String(16), nullable=False, default='chat', server_default='chat')
    model_name: Mapped[str] = mapped_column(String(160), nullable=False)
    options: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    credential_reference_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)


class ModelProviderRecord(Base):
    """Tenant-scoped provider; a non-null owner restricts all use to that user."""

    __tablename__ = 'model_providers'
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id'), nullable=False)
    owner_user_id: Mapped[UUID | None] = mapped_column(ForeignKey('users.id'))
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    credential_id: Mapped[UUID] = mapped_column(ForeignKey('credential_references.id'), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProviderModelRecord(Base):
    """Active association between a provider and a model profile."""

    __tablename__ = 'provider_models'
    profile_id: Mapped[UUID] = mapped_column(ForeignKey('model_profiles.id'), primary_key=True)
    provider_id: Mapped[UUID] = mapped_column(ForeignKey('model_providers.id'), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class ModelDefaultRecord(Base):
    """Per-Tenant personal UUID or tenant preference, one per model type; never an execution override."""

    __tablename__ = 'model_defaults'
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id'), primary_key=True)
    scope_key: Mapped[str] = mapped_column(String(36), primary_key=True)
    model_type: Mapped[str] = mapped_column(String(16), primary_key=True, default='chat', server_default='chat')
    model_profile_id: Mapped[UUID] = mapped_column(ForeignKey('model_profiles.id'), nullable=False)

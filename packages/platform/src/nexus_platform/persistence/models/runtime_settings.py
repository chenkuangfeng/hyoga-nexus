"""Versioned Native defaults: platform singleton and sparse space-owned overrides."""
from typing import Any
from uuid import UUID
from sqlalchemy import JSON, CheckConstraint, Integer, ForeignKey, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from ..base import Base


class GlobalRuntimeSettingsRecord(Base):
    """Singleton settings document; writes compare version to avoid lost administrator edits."""
    __tablename__ = 'global_runtime_settings'
    __table_args__ = (CheckConstraint('id = 1', name='ck_global_runtime_singleton'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    defaults: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    hard_limits: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class TenantRuntimeSettingsRecord(Base):
    """Partial Native defaults owned by one space; global ceilings remain platform-owned."""
    __tablename__ = 'tenant_runtime_settings'
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey('tenants.id', ondelete='CASCADE'), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    overrides: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)

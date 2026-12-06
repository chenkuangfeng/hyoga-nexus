"""Versioned independent Native defaults owned by each space."""
from typing import Any
from uuid import UUID
from sqlalchemy import JSON, CheckConstraint, Integer, ForeignKey, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from ..base import Base


class TenantRuntimeSettingsRecord(Base):
    """Complete independent Native defaults owned by one space."""
    __tablename__ = 'tenant_runtime_settings'
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey('tenants.id', ondelete='CASCADE'), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    defaults: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)

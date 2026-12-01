"""Versioned, platform-wide Native execution defaults; one reserved singleton row."""
from typing import Any
from sqlalchemy import JSON, CheckConstraint, Integer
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

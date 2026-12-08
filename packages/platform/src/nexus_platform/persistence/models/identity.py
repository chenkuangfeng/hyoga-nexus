"""SQLAlchemy identity mappings: an internal user and the external identities that map to it.

A user is the platform's own identity. Each external identity (web login, WeCom, WeChat,
QQ, OIDC …) is a row in `user_identities` keyed by (provider, scope, external_id). `scope`
is '' for providers without tenant-scoped IDs; WeCom userids will use the corp id.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid, false
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base


class UserRecord(Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("uq_users_email", "email", unique=True),
        Index("uq_users_workspace_dir_name", "workspace_dir_name", unique=True),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    display_name: Mapped[str | None] = mapped_column(String(160))
    #: Stable filesystem directory name under ``.../users/`` (openspec 2026-12-08-workspace-agent-layout).
    workspace_dir_name: Mapped[str | None] = mapped_column(String(120))
    # Login identifier of the email login (openspec 2026-11-03). Nullable until the email login lands.
    email: Mapped[str | None] = mapped_column(String(255))
    # Set for accounts created with an initial password; cleared when the owner changes it.
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # Preferences the user chose (currently `last_active_tenant_id`); validated by `auth.preferences`.
    preferences: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    # Platform-wide flag: may manage organization trees and bind them to spaces. Set by an operator
    # (see `nexus_platform.orgs.service.set_platform_admin`), never through a tenant role.
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class UserIdentityRecord(Base):
    __tablename__ = "user_identities"
    __table_args__ = (
        UniqueConstraint("provider", "scope", "external_id", name="uq_user_identities_provider_scope_external"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(String(128), nullable=False)
    scope: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

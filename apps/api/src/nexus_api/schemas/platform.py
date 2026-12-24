from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import AliasChoices, AliasPath, BaseModel, Field


class TenantCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)


class TenantUpdate(BaseModel):
    """Partial update of the current space: fields left out keep their value; `description: ""` clears it."""

    name: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=500)


class TenantView(BaseModel):
    """Enterprise metadata; code is the existing public sign-in identifier, never its internal UUID."""

    id: UUID
    name: str
    code: str | None = None
    kind: str = "enterprise"
    description: str | None = None
    role: str
    status: str
    created_at: datetime


class MemberCreate(BaseModel):
    issuer: str = Field(min_length=1, max_length=128)
    subject: str = Field(min_length=1, max_length=255)
    role: Literal["admin", "contributor", "viewer"] = "contributor"


class MemberRoleUpdate(BaseModel):
    role: Literal["owner", "admin", "contributor", "viewer"]


class MemberStatusUpdate(BaseModel):
    """Explicit reversible membership transition; revoked memberships use DELETE."""

    status: Literal["active", "suspended"]


class MemberView(BaseModel):
    """An active or suspended membership. `email`, `username` and `display_name` come from the user, so member lists can
    show who each person is; they are None when the user has no such field."""

    tenant_id: UUID
    user_id: UUID
    role: str
    status: str
    joined_at: datetime
    suspended_at: datetime | None = None
    email: str | None = None
    username: str | None = None
    display_name: str | None = None


class CredentialReferenceInput(BaseModel):
    backend: str = Field(min_length=1, max_length=80)
    handle: str = Field(min_length=1, max_length=512)


class CredentialReferenceView(BaseModel):
    id: UUID
    tenant_id: UUID
    backend: str
    status: str
    created_at: datetime


class ModelProfileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    provider: str = Field(min_length=1, max_length=100)
    model_name: str = Field(min_length=1, max_length=160)
    options: dict[str, Any] = Field(default_factory=dict)
    credential_reference_id: UUID | None = None


class ModelProfileUpdate(BaseModel):
    model_name: str = Field(min_length=1, max_length=160)
    options: dict[str, Any] = Field(default_factory=dict)
    credential_reference_id: UUID | None = None


class ModelProfileView(BaseModel):
    id: UUID
    tenant_id: UUID
    name: str
    provider: str
    model_type: str = "chat"
    model_name: str
    options: dict[str, Any]
    credential_reference_id: UUID | None
    created_at: datetime
    updated_at: datetime


class ResourceBindingInput(BaseModel):
    kind: str = Field(min_length=1, max_length=64)
    resource_id: str = Field(min_length=1, max_length=255)
    resource_version_id: str | None = Field(default=None, max_length=255)
    source_tenant_id: UUID | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class AgentInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    runtime_type: Literal["native", "codex", "claude_code", "deepseek_harness"] = "native"
    instructions: str = Field(default="", max_length=100000)
    model_profile_id: UUID
    budgets: dict[str, Any] = Field(default_factory=dict)
    resource_bindings: list[ResourceBindingInput] = Field(default_factory=list)


class AgentView(BaseModel):
    public_tool_count: int = 0
    id: UUID
    tenant_id: UUID
    name: str
    description: str
    status: str
    runtime_type: str
    instructions: str
    model_profile_id: UUID | None
    budgets: dict[str, Any]
    resource_bindings: list[dict[str, Any]]
    #: ``personal`` or ``enterprise`` (openspec 2026-11-11-enterprise-saas decision 2).
    ownership: str = "enterprise"
    #: The caller created the agent.
    owned_by_me: bool = False
    #: The caller may edit and manage the agent (its creator, or an enterprise agent manager).
    can_maintain: bool = False
    created_at: datetime
    updated_at: datetime


class MemorySnapshotView(BaseModel):
    """Whether a session has a frozen memory index, and whether published memory has changed since."""
    exists: bool
    created_at: datetime | None = None
    stale: bool = False


class SessionCreate(BaseModel):
    agent_id: UUID
    title: str = Field(default="", max_length=255)


class SessionMessageAction(BaseModel):
    """A message boundary selected for branching or rewinding a conversation."""
    message_id: UUID


class SessionDeletionPending(BaseModel):
    """A durable deletion accepted while execution shutdown or file cleanup is pending."""
    status: Literal['deleting'] = 'deleting'


class BatchDeleteSessionsInput(BaseModel):
    """Batch permanent deletion request for up to 50 owned sessions in one space."""
    session_ids: list[UUID] = Field(min_length=1, max_length=50)
    force: bool = True


class BatchDeleteSessionFailure(BaseModel):
    """One session that could not be deleted during a batch request."""
    session_id: UUID
    code: str
    message: str


class BatchDeleteSessionsView(BaseModel):
    """Per-session outcome summary for a batch deletion request."""
    deleted: list[UUID] = Field(default_factory=list)
    pending: list[UUID] = Field(default_factory=list)
    failed: list[BatchDeleteSessionFailure] = Field(default_factory=list)


class SessionView(BaseModel):
    id: UUID
    tenant_id: UUID
    owner_user_id: UUID
    agent_id: UUID
    runtime_type: str
    title: str
    status: str
    created_at: datetime
    updated_at: datetime


class FileReference(BaseModel):
    """工作区修订或不可变登记产物，名称和实际作用域由服务端解析。"""
    path: str = Field(default="", max_length=1000)
    revision: str = Field(default="", max_length=64)
    artifact_id: UUID | None = None


class RunCreate(BaseModel):
    file_refs: list[FileReference] = Field(default_factory=list, max_length=12)
    message: str = Field(min_length=1, max_length=100000)


class RunView(BaseModel):
    runtime_type: str | None = Field(default=None, validation_alias=AliasChoices(
        "runtime_type", AliasPath("config_snapshot", "runtime_type")
    ))
    id: UUID
    tenant_id: UUID
    session_id: UUID
    principal_id: UUID
    status: str
    attempt: int
    error_code: str | None
    error_message: str | None
    error_details: dict[str, str | int | float] = Field(default_factory=dict)
    created_at: datetime
    started_at: datetime | None
    ended_at: datetime | None
    # 1-based place in the session queue while queued; None otherwise.
    queue_position: int | None = None
    # True while the newest run.watchdog_alert has no acknowledgement or later progress.
    attention_required: bool = False


class RunEventView(BaseModel):
    event_id: UUID
    run_id: UUID
    sequence: int
    event_type: str
    schema_version: int
    payload: dict[str, Any]
    occurred_at: datetime
    #: True for live-only text (``message.delta`` on a channel that keeps it off the database): it has no
    #: stored sequence, so ``sequence`` is only the position of the last stored event before it.
    ephemeral: bool = False


class RunTrajectoryRecordView(BaseModel):
    context_sources: dict[str, int] | None = None
    id: UUID
    run_id: UUID
    sequence: int
    turn: int
    attempt: int
    purpose: str
    status: str
    input_estimate_tokens: int
    run_total_tokens: int | None
    request_snapshot: dict[str, Any]
    response_snapshot: dict[str, Any]
    usage: dict[str, int]
    error_code: str | None
    started_at: datetime
    completed_at: datetime | None


class ResourceGrantCreate(BaseModel):
    source_tenant_id: UUID
    kind: str = Field(min_length=1, max_length=64)
    resource_id: str = Field(min_length=1, max_length=255)
    permissions: list[Literal["read", "use"]] = Field(min_length=1)


class ResourceGrantView(BaseModel):
    id: UUID
    source_tenant_id: UUID
    target_tenant_id: UUID
    kind: str
    resource_id: str
    permissions: list[str]
    created_at: datetime


class InputResponse(BaseModel):
    input_request_id: UUID
    response: str = Field(min_length=1, max_length=100000)


class RoleInput(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    menus: list[str] = Field(default_factory=list, max_length=32)
    apis: list[str] = Field(default_factory=list, max_length=64)


class RoleGrantsInput(BaseModel):
    menus: list[str] = Field(default_factory=list, max_length=32)
    apis: list[str] = Field(default_factory=list, max_length=64)


class RoleView(BaseModel):
    id: UUID
    tenant_id: UUID
    name: str
    menus: list[str]
    apis: list[str]
    #: Built-in roles (security_admin, auditor) cannot be changed, only assigned.
    builtin: bool = False
    created_at: datetime
    updated_at: datetime


class PermissionsView(BaseModel):
    menus: list[str]
    apis: list[str]


class PermissionCatalogView(BaseModel):
    menus: list[str]
    apis: list[str]


class AgentGrantsInput(BaseModel):
    permissions: list[Literal["view", "run"]] = Field(default_factory=list, max_length=2)


class AgentGrantsView(BaseModel):
    role_id: UUID
    agent_id: UUID
    permissions: list[str]


class RoleAssignmentView(BaseModel):
    user_id: UUID
    role_id: UUID


class AgentGrantRowView(BaseModel):
    role_id: UUID
    agent_id: UUID
    permission: str


class AccountCreate(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    email: str = Field(min_length=3, max_length=255)
    display_name: str = Field(default="", max_length=160)
    password: str = Field(min_length=10, max_length=256)
    role: Literal["admin", "contributor", "viewer"] = "contributor"


class AccountView(BaseModel):
    user_id: UUID
    username: str
    role: str

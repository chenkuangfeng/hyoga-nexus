"""Submission configuration snapshots; no mapped entities or credentials cross this boundary."""
from dataclasses import dataclass
from typing import Any
from uuid import UUID


@dataclass(frozen=True)
class AuthorizedMember:
    """Current user and membership role resolved within the write transaction."""
    user_id: UUID
    role: str


@dataclass(frozen=True)
class SubmissionSession:
    """Owner-scoped Session agent and state read while holding its row lock."""
    id: UUID
    agent_id: UUID
    status: str
    kind: str = "chat"


@dataclass(frozen=True)
class ActiveAgent:
    """Agent values needed to freeze a Run's execution configuration."""
    id: UUID
    tenant_id: UUID
    runtime_type: str
    model_profile_id: UUID
    budgets: dict[str, Any]
    status: str


@dataclass(frozen=True)
class BoundResource:
    """A resource binding describes requested access; current grants still need checking."""
    id: UUID
    kind: str
    resource_id: str
    resource_version_id: str
    source_tenant_id: UUID
    binding_config: dict[str, Any]

    def snapshot(self) -> dict[str, Any]:
        """Use the existing persisted JSON keys; empty version means an unversioned reference."""
        return {
            "kind": self.kind, "resource_id": self.resource_id,
            "resource_version_id": self.resource_version_id or None,
            "source_tenant_id": str(self.source_tenant_id),
            "binding_id": str(self.id), "config": self.binding_config,
        }


@dataclass(frozen=True)
class ActiveModel:
    """Model profile identifiers; only a credential reference is retained."""
    id: UUID
    tenant_id: UUID
    credential_reference_id: UUID | None

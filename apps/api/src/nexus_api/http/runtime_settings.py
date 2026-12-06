"""Separately authorized platform policy and space-owned Native defaults APIs."""
from typing import Any
from uuid import UUID
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from nexus_core.platform import Principal
from nexus_api.dependencies.platform import get_database_session, get_principal
from nexus_platform.runs import space_settings

space_router = APIRouter(prefix='/api/v1/tenants/{tenant_id}/runtime-settings', tags=['Space runtime settings'])


class SpaceRuntimeSettingsInput(BaseModel):
    """Complete six-field space settings with optimistic concurrency."""
    model_config = ConfigDict(extra='forbid')
    defaults: dict[str, dict[str, Any]]
    expected_version: int = Field(strict=True, ge=0)


@space_router.get('')
def get_space_runtime_settings(tenant_id: UUID, principal: Principal = Depends(get_principal),
                               db: Session = Depends(get_database_session)):
    """Read one space after current membership and owner/admin checks."""
    return space_settings.load(db, principal, tenant_id)


@space_router.put('')
def put_space_runtime_settings(tenant_id: UUID, body: SpaceRuntimeSettingsInput,
                               principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    """Save independent defaults for subsequent Runs in this space only."""
    return space_settings.save(db, principal, tenant_id, body.defaults, body.expected_version)

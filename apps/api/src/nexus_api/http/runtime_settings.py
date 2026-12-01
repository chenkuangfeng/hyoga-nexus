"""Platform-scoped Native policy API; tenant roles never grant write access."""
from typing import Any
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from nexus_core.platform import Principal
from nexus_api.dependencies.platform import get_database_session, get_principal
from nexus_platform.runs import global_settings

router = APIRouter(prefix='/api/v1/platform/runtime-settings', tags=['Platform runtime settings'])


class RuntimeSettingsInput(BaseModel):
    """Atomic policy document with an optimistic concurrency version."""
    model_config = ConfigDict(extra='forbid')
    defaults: dict[str, dict[str, Any]]
    hard_limits: dict[str, Any]
    expected_version: int = Field(strict=True, ge=0)


@router.get('')
def get_runtime_settings(principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    """Return managed fields, global defaults and hard limits to a platform administrator."""
    return global_settings.load(db, principal)


@router.put('')
def put_runtime_settings(body: RuntimeSettingsInput, principal: Principal = Depends(get_principal),
                         db: Session = Depends(get_database_session)):
    """Persist one validated policy version; effective only for subsequently submitted Runs."""
    return global_settings.save(db, principal, body.defaults, body.hard_limits, body.expected_version)

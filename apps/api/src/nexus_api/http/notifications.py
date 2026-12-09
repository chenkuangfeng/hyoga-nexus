"""Tenant-scoped in-app notification endpoints (openspec 2026-12-09-automation-platform, phase 2)."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from nexus_core.platform import Principal
from nexus_platform.schedule import notifications
from nexus_api.dependencies.platform import get_database_session, get_principal

router = APIRouter(prefix='/api/v1/tenants/{tenant_id}/notifications', tags=['Notifications'])


class MarkReadRequest(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=200)


@router.get('')
def list_notifications(
    tenant_id: UUID,
    limit: int = Query(30, ge=1, le=notifications.MAX_LIMIT),
    unread_only: bool = Query(False),
    cursor: str = Query(''),
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_database_session),
) -> dict[str, Any]:
    return notifications.list_notifications(db, principal, tenant_id, limit=limit, unread_only=unread_only, cursor=cursor)


@router.post('/read')
def mark_notifications_read(
    tenant_id: UUID,
    body: MarkReadRequest,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_database_session),
) -> dict[str, Any]:
    updated = notifications.mark_read(db, principal, tenant_id, ids=body.ids)
    return {'updated': updated}


@router.delete('/read')
def clear_read_notifications(
    tenant_id: UUID,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_database_session),
) -> dict[str, Any]:
    deleted = notifications.clear_read(db, principal, tenant_id)
    return {'deleted': deleted}

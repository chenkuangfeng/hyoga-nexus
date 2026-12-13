"""Tenant administrator background-job monitoring (openspec 2026-12-13-background-job-orchestration)."""
from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from nexus_api.dependencies.platform import get_database_session, get_principal
from nexus_core.platform import Principal
from nexus_platform.jobs.service import cancel_background_job, get_background_job, list_background_jobs

router = APIRouter(prefix='/api/v1/tenants/{tenant_id}/admin/jobs', tags=['Background Jobs'])
JobState = Literal['pending', 'running', 'succeeded', 'failed', 'cancelled']


@router.get('')
def list_jobs(tenant_id: UUID, state: JobState | None = None, kind: str | None = Query(None, max_length=64),
              lane: str | None = Query(None, max_length=32), offset: int = Query(0, ge=0),
              limit: int = Query(50, ge=1, le=200), principal: Principal = Depends(get_principal),
              db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return list_background_jobs(db, principal, tenant_id, state=state, kind=kind, lane=lane,
                                offset=offset, limit=limit)


@router.get('/{job_id}')
def get_job(tenant_id: UUID, job_id: UUID, principal: Principal = Depends(get_principal),
            db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return {'job': get_background_job(db, principal, tenant_id, job_id)}


@router.post('/{job_id}/cancel')
def cancel_job(tenant_id: UUID, job_id: UUID, principal: Principal = Depends(get_principal),
               db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return {'job': cancel_background_job(db, principal, tenant_id, job_id)}

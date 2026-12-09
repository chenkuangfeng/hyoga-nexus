"""Scheduled task & automation event endpoints (openspec 2026-12-09-automation-platform, phases 1-3)."""
from __future__ import annotations

import json
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from nexus_core.platform import Principal
from nexus_platform.persistence.models.schedule import AutomationEventRuleRecord
from nexus_platform.schedule import events as event_service
from nexus_platform.schedule import service
from nexus_api.dependencies.platform import get_database_session, get_principal

router = APIRouter(prefix='/api/v1/tenants/{tenant_id}/schedules', tags=['Schedules'])
webhooks_router = APIRouter(prefix='/api/v1/webhooks/automations', tags=['AutomationWebhooks'])


class ScheduleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default='', max_length=500)
    prompt: str = Field(default='', max_length=service.MAX_PROMPT_CHARS)
    agent_id: UUID
    model_profile_id: UUID | None = None
    schedule: dict[str, Any]
    timezone: str = Field(default='UTC', max_length=64)
    session_mode: Literal['per_run', 'persistent'] = 'per_run'
    carry_last_result: bool = False
    misfire_policy: Literal['skip', 'run_once'] = 'skip'
    overlap_policy: Literal['skip', 'queue'] = 'skip'
    access_level: Literal['read_only', 'auto_write'] = 'read_only'
    limits: dict[str, Any] | None = None
    max_runs: int | None = Field(default=None, ge=1)
    end_at: str | None = Field(default=None, max_length=64)
    max_consecutive_failures: int = Field(default=3, ge=0, le=20)
    notify_on_success: bool = False
    active_hours: dict[str, Any] | None = None
    delivery_config: dict[str, Any] | None = None
    stop_condition: str | None = Field(default=None, max_length=500)
    execution_mode: Literal['agent', 'script_then_agent', 'script_only'] = 'agent'
    pre_script: dict[str, Any] | None = None
    context_from_job_id: UUID | None = None
    trigger_mode: Literal['schedule', 'event', 'hybrid'] = 'schedule'


class ScheduleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    prompt: str | None = Field(default=None, max_length=service.MAX_PROMPT_CHARS)
    model_profile_id: UUID | None = None
    schedule: dict[str, Any] | None = None
    timezone: str | None = Field(default=None, max_length=64)
    session_mode: Literal['per_run', 'persistent'] | None = None
    carry_last_result: bool | None = None
    misfire_policy: Literal['skip', 'run_once'] | None = None
    overlap_policy: Literal['skip', 'queue'] | None = None
    access_level: Literal['read_only', 'auto_write'] | None = None
    limits: dict[str, Any] | None = None
    max_runs: int | None = Field(default=None, ge=1)
    end_at: str | None = Field(default=None, max_length=64)
    max_consecutive_failures: int | None = Field(default=None, ge=0, le=20)
    notify_on_success: bool | None = None
    active_hours: dict[str, Any] | None = None
    delivery_config: dict[str, Any] | None = None
    stop_condition: str | None = Field(default=None, max_length=500)
    execution_mode: Literal['agent', 'script_then_agent', 'script_only'] | None = None
    pre_script: dict[str, Any] | None = None
    context_from_job_id: UUID | None = None
    trigger_mode: Literal['schedule', 'event', 'hybrid'] | None = None


class SchedulePreview(BaseModel):
    schedule: dict[str, Any]
    timezone: str = Field(default='UTC', max_length=64)
    count: int = Field(default=3, ge=1, le=service.PREVIEW_MAX)


class EventRuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    source_kind: Literal['webhook', 'kb_sync', 'market_alert', 'internal']
    filter_expr: dict[str, Any] = Field(default_factory=dict)
    dedupe_window_seconds: int = Field(default=300, ge=0, le=86400)
    cooldown_seconds: int = Field(default=60, ge=0, le=86400)


@router.get('')
def list_schedules(tenant_id: UUID, scope: Literal['mine', 'all'] = Query('mine'),
                   principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return {'items': service.list_jobs_detailed(db, principal, tenant_id, scope)}


@router.post('', status_code=201)
def create_schedule(tenant_id: UUID, body: ScheduleCreate, principal: Principal = Depends(get_principal),
                    db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return service.create_job_for_agent(
        db, principal, tenant_id,
        agent_id=body.agent_id,
        name=body.name,
        description=body.description,
        prompt=body.prompt,
        rule=body.schedule,
        timezone_name=body.timezone,
        model_profile_id=body.model_profile_id,
        session_mode=body.session_mode,
        carry_last_result=body.carry_last_result,
        misfire_policy=body.misfire_policy,
        overlap_policy=body.overlap_policy,
        access_level=body.access_level,
        limits=body.limits,
        max_runs=body.max_runs,
        end_at=body.end_at,
        max_consecutive_failures=body.max_consecutive_failures,
        notify_on_success=body.notify_on_success,
        active_hours=body.active_hours,
        delivery_config=body.delivery_config,
        stop_condition=body.stop_condition,
        execution_mode=body.execution_mode,
        pre_script=body.pre_script,
        context_from_job_id=body.context_from_job_id,
        trigger_mode=body.trigger_mode,
    )


@router.post('/preview')
def preview_schedule(tenant_id: UUID, body: SchedulePreview, principal: Principal = Depends(get_principal),
                     db: Session = Depends(get_database_session)) -> dict[str, Any]:
    service.list_jobs(db, principal, tenant_id)
    return {'times': service.preview(body.schedule, body.timezone, body.count)}


@router.get('/by-session/{session_id}')
def get_schedule_by_session(tenant_id: UUID, session_id: str, principal: Principal = Depends(get_principal),
                            db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return service.get_job_by_session(db, principal, tenant_id, session_id)


@router.post('/runs/{job_run_id}/cancel')
def cancel_schedule_run(tenant_id: UUID, job_run_id: str, principal: Principal = Depends(get_principal),
                        db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return service.cancel_job_run(db, principal, tenant_id, job_run_id)


@router.get('/{job_id}')
def get_schedule(tenant_id: UUID, job_id: str, principal: Principal = Depends(get_principal),
                 db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return service.get_job(db, principal, tenant_id, job_id)


@router.patch('/{job_id}')
def update_schedule(tenant_id: UUID, job_id: str, body: ScheduleUpdate, principal: Principal = Depends(get_principal),
                    db: Session = Depends(get_database_session)) -> dict[str, Any]:
    provided = body.model_fields_set
    return service.update_job(
        db, principal, tenant_id, job_id,
        name=body.name,
        description=body.description,
        prompt=body.prompt,
        rule=body.schedule,
        timezone_name=body.timezone,
        model_profile_id=body.model_profile_id,
        clear_model_profile=('model_profile_id' in provided and body.model_profile_id is None),
        session_mode=body.session_mode,
        carry_last_result=body.carry_last_result,
        misfire_policy=body.misfire_policy,
        overlap_policy=body.overlap_policy,
        access_level=body.access_level,
        limits=body.limits,
        max_runs=body.max_runs,
        clear_max_runs=('max_runs' in provided and body.max_runs is None),
        end_at=body.end_at,
        clear_end_at=('end_at' in provided and not body.end_at),
        max_consecutive_failures=body.max_consecutive_failures,
        notify_on_success=body.notify_on_success,
        active_hours=body.active_hours,
        clear_active_hours=('active_hours' in provided and not body.active_hours),
        delivery_config=body.delivery_config,
        stop_condition=body.stop_condition,
        clear_stop_condition=('stop_condition' in provided and not body.stop_condition),
        execution_mode=body.execution_mode,
        pre_script=body.pre_script,
        context_from_job_id=body.context_from_job_id,
        clear_context_from=('context_from_job_id' in provided and body.context_from_job_id is None),
        trigger_mode=body.trigger_mode,
    )


@router.post('/{job_id}/pause')
def pause_schedule(tenant_id: UUID, job_id: str, principal: Principal = Depends(get_principal),
                   db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return service.change_state(db, principal, tenant_id, job_id, 'pause')


@router.post('/{job_id}/resume')
def resume_schedule(tenant_id: UUID, job_id: str, principal: Principal = Depends(get_principal),
                    db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return service.change_state(db, principal, tenant_id, job_id, 'resume')


@router.delete('/{job_id}', status_code=204)
def delete_schedule(tenant_id: UUID, job_id: str, principal: Principal = Depends(get_principal),
                    db: Session = Depends(get_database_session)) -> Response:
    service.change_state(db, principal, tenant_id, job_id, 'delete')
    return Response(status_code=204)


@router.post('/{job_id}/run', status_code=202)
def run_schedule_now(tenant_id: UUID, job_id: str, principal: Principal = Depends(get_principal),
                     db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return service.run_now(db, principal, tenant_id, job_id)


@router.get('/{job_id}/runs')
def list_schedule_runs(tenant_id: UUID, job_id: str,
                       limit: int = Query(20, ge=1, le=service.RUNS_MAX),
                       offset: int = Query(0, ge=0),
                       principal: Principal = Depends(get_principal),
                       db: Session = Depends(get_database_session)) -> dict[str, Any]:
    items, total = service.list_runs_paged(db, principal, tenant_id, job_id, limit=limit, offset=offset)
    return {'items': items, 'total': total}


@router.get('/{job_id}/runs/{job_run_id}')
def get_schedule_run(tenant_id: UUID, job_id: str, job_run_id: str,
                     principal: Principal = Depends(get_principal),
                     db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return service.get_job_run(db, principal, tenant_id, job_id, job_run_id)


@router.get('/{job_id}/runs/{job_run_id}/deliveries')
def list_schedule_run_deliveries(tenant_id: UUID, job_id: str, job_run_id: str,
                                 principal: Principal = Depends(get_principal),
                                 db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return {'items': service.list_run_deliveries(db, principal, tenant_id, job_id, job_run_id)}


@router.get('/{job_id}/event-rules')
def list_schedule_event_rules(tenant_id: UUID, job_id: str,
                              principal: Principal = Depends(get_principal),
                              db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return {'items': event_service.list_event_rules(db, principal, tenant_id, job_id)}


@router.post('/{job_id}/event-rules', status_code=201)
def create_schedule_event_rule(tenant_id: UUID, job_id: str, body: EventRuleCreate,
                               principal: Principal = Depends(get_principal),
                               db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return event_service.create_event_rule(
        db, principal, tenant_id, job_id,
        name=body.name,
        source_kind=body.source_kind,
        filter_expr=body.filter_expr,
        dedupe_window_seconds=body.dedupe_window_seconds,
        cooldown_seconds=body.cooldown_seconds,
    )


@router.delete('/{job_id}/event-rules/{rule_id}', status_code=204)
def delete_schedule_event_rule(tenant_id: UUID, job_id: str, rule_id: str,
                               principal: Principal = Depends(get_principal),
                               db: Session = Depends(get_database_session)) -> Response:
    event_service.delete_event_rule(db, principal, tenant_id, job_id, rule_id)
    return Response(status_code=204)


@webhooks_router.post('/{rule_id}', status_code=202)
async def receive_automation_webhook(
    rule_id: UUID,
    request: Request,
    x_nexus_signature: str = Header(default='', alias='X-Nexus-Signature'),
    x_nexus_event_id: str = Header(default='', alias='X-Nexus-Event-Id'),
    db: Session = Depends(get_database_session),
) -> dict[str, Any]:
    raw_body = await request.body()
    if len(raw_body) > 256 * 1024:
        raise HTTPException(status_code=413, detail='webhook payload too large')
    with db.begin():
        rule = db.get(AutomationEventRuleRecord, rule_id)
        if rule is None or not rule.enabled or rule.source_kind != 'webhook':
            raise HTTPException(status_code=404, detail='webhook rule not found')
        if not event_service.verify_webhook_signature(rule, raw_body, x_nexus_signature):
            raise HTTPException(status_code=401, detail='invalid webhook signature')
    try:
        payload = json.loads(raw_body.decode('utf-8') or '{}')
    except ValueError:
        raise HTTPException(status_code=400, detail='webhook body must be valid JSON') from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail='webhook JSON body must be an object')
    ext_id = x_nexus_event_id or str(payload.get('event_id') or payload.get('id') or '')
    return event_service.ingest_event_for_rule(db, rule_id, external_event_id=ext_id, payload=payload)

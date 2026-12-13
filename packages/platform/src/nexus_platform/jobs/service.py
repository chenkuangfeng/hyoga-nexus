"""Tenant-scoped background job monitoring and cancellation."""
from __future__ import annotations

import json
import re
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from nexus_core.platform import Principal
from nexus_platform.authz.audit import audit
from nexus_platform.identity.service import require_membership, resolve_user
from nexus_platform.persistence.models import BackgroundJobRecord
from nexus_platform.tenants.service import ADMIN_ROLES

_SENSITIVE = ('secret', 'token', 'password', 'credential', 'api_key', 'access_key', 'private_key')
_MAX_ERROR = 2000
_MAX_PAYLOAD = 32_768
_BEARER = re.compile(r'(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}')
_NAMED_SECRET = re.compile(
    r'(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|password|credential|authorization)'
    r'(\s*[:=]\s*)([^\s,;]+)')
_OPENAI_KEY = re.compile(r'\bsk-[A-Za-z0-9_-]{8,}')


def _admin(db: Session, principal: Principal, tenant_id: UUID) -> UUID:
    user = resolve_user(db, principal)
    require_membership(db, tenant_id, user.id, roles=ADMIN_ROLES)
    return user.id


def _safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): ('***' if any(word in str(key).casefold() for word in _SENSITIVE) else _safe(item))
                for key, item in value.items()}
    if isinstance(value, list):
        return [_safe(item) for item in value]
    return value


def _error_text(value: str | None) -> str | None:
    """Keep diagnostic errors useful while removing common credential shapes."""
    if not value:
        return None
    text = str(value)[:_MAX_ERROR]
    text = _BEARER.sub(r'\1***', text)
    text = _NAMED_SECRET.sub(lambda match: f'{match.group(1)}{match.group(2)}***', text)
    return _OPENAI_KEY.sub('sk-***', text)


def job_view(row: BackgroundJobRecord, *, detail: bool = False) -> dict[str, Any]:
    value = {
        'id': str(row.id),
        'tenant_id': str(row.tenant_id) if row.tenant_id else None,
        'kind': row.kind,
        'lane': row.lane,
        'state': row.state,
        'priority': row.priority,
        'resource_kind': row.resource_kind,
        'resource_id': row.resource_id,
        'attempts': row.attempts,
        'max_attempts': row.max_attempts,
        'last_error': _error_text(row.last_error),
        'cancellation_requested_at': row.cancellation_requested_at.isoformat()
        if row.cancellation_requested_at else None,
        'run_at': row.run_at.isoformat(),
        'started_at': row.started_at.isoformat() if row.started_at else None,
        'finished_at': row.finished_at.isoformat() if row.finished_at else None,
        'created_at': row.created_at.isoformat(),
        'updated_at': row.updated_at.isoformat(),
        'can_cancel': row.state in ('pending', 'running') and row.cancellation_requested_at is None,
    }
    if detail:
        payload = _safe(dict(row.payload or {}))
        if len(json.dumps(payload, ensure_ascii=False, default=str)) > _MAX_PAYLOAD:
            payload = {'truncated': True}
        value['payload'] = payload
        value['dedupe_key'] = row.dedupe_key[:255] if row.dedupe_key else None
        value['heartbeat_at'] = row.heartbeat_at.isoformat() if row.heartbeat_at else None
    return value


def list_background_jobs(db: Session, principal: Principal, tenant_id: UUID, *, state: str | None = None,
                         kind: str | None = None, lane: str | None = None, offset: int = 0,
                         limit: int = 50) -> dict[str, Any]:
    """List this tenant's job history; no system/global maintenance rows are exposed."""
    _admin(db, principal, tenant_id)
    if offset < 0 or not 1 <= limit <= 200:
        raise ValueError('offset must be >= 0 and limit must be in [1, 200]')
    conditions = [BackgroundJobRecord.tenant_id == tenant_id]
    if state:
        conditions.append(BackgroundJobRecord.state == state)
    if kind:
        conditions.append(BackgroundJobRecord.kind == kind)
    if lane:
        conditions.append(BackgroundJobRecord.lane == lane)
    total = db.scalar(select(func.count()).select_from(BackgroundJobRecord).where(*conditions)) or 0
    rows = db.scalars(select(BackgroundJobRecord).where(*conditions)
                      .order_by(BackgroundJobRecord.created_at.desc(), BackgroundJobRecord.id.desc())
                      .offset(offset).limit(limit)).all()
    return {'items': [job_view(row) for row in rows], 'total': int(total), 'offset': offset, 'limit': limit}


def get_background_job(db: Session, principal: Principal, tenant_id: UUID, job_id: UUID) -> dict[str, Any]:
    _admin(db, principal, tenant_id)
    row = db.scalar(select(BackgroundJobRecord).where(
        BackgroundJobRecord.id == job_id, BackgroundJobRecord.tenant_id == tenant_id))
    if row is None:
        from nexus_platform.errors import NotFound
        raise NotFound('Background job not found')
    return job_view(row, detail=True)


def cancel_background_job(db: Session, principal: Principal, tenant_id: UUID, job_id: UUID) -> dict[str, Any]:
    """Authorize and request cancellation; domain handlers stop at their next safe point."""
    from nexus_core.platform import utc_now
    from .repository import cancel_row
    from nexus_platform.errors import NotFound
    with db.begin():
        user_id = _admin(db, principal, tenant_id)
        row = db.scalar(select(BackgroundJobRecord).where(
            BackgroundJobRecord.id == job_id, BackgroundJobRecord.tenant_id == tenant_id).with_for_update())
        if row is None:
            raise NotFound('Background job not found')
        previous = row.state
        cancel_row(row)
        _cancel_domain(db, row, utc_now())
        audit(db, tenant_id, user_id, 'background_job.cancel_requested', 'background_job', str(job_id),
              {'kind': row.kind, 'state': previous})
        return job_view(row, detail=True)


def _cancel_domain(db: Session, row: BackgroundJobRecord, now) -> None:
    """Keep the existing domain state machine consistent with a unified-job cancellation."""
    from nexus_platform.persistence.models import (FaqEntryRecord, GraphBuildRecord, KnowledgeDocumentVersionRecord,
                                                    KnowledgeJobRecord, MemoryCaptureJobRecord, WikiPageRecord)
    if row.resource_kind == 'knowledge_job' and row.resource_id:
        try:
            job = db.get(KnowledgeJobRecord, UUID(row.resource_id), with_for_update=True)
        except ValueError:
            return
        if job is None or job.state not in ('pending', 'running'):
            return
        job.state, job.updated_at = 'cancelled', now
        version = db.get(KnowledgeDocumentVersionRecord, job.version_id) if job.version_id else None
        if job.kind == 'index' and version is not None and version.state not in ('ready', 'superseded'):
            version.state, version.updated_at = 'cancelled', now
            version.error_message = '后台任务已取消'
    elif row.resource_kind == 'graph_build' and row.resource_id:
        try:
            build = db.get(GraphBuildRecord, UUID(row.resource_id), with_for_update=True)
        except ValueError:
            return
        if build is not None and build.state in ('pending', 'running'):
            progress = dict(build.progress) if isinstance(build.progress, dict) else {}
            events = progress.get('events') if isinstance(progress.get('events'), list) else []
            progress['events'] = [*events[-11:], {'at': now.isoformat(), 'stage': 'cancelled',
                                                  'message': '构建已取消'}]
            build.state, build.stage, build.progress, build.updated_at = 'cancelled', 'cancelled', progress, now
    elif row.resource_kind == 'skill_version' and row.resource_id:
        from nexus_platform.persistence.models import SkillVersionRecord
        try:
            version = db.get(SkillVersionRecord, UUID(row.resource_id), with_for_update=True)
        except ValueError:
            return
        if version is not None and version.build_state == 'installing':
            version.build_state, version.build_error = 'failed', 'install_stopped'
    elif row.resource_kind == 'memory_capture_job' and row.resource_id:
        try:
            job = db.get(MemoryCaptureJobRecord, UUID(row.resource_id), with_for_update=True)
        except ValueError:
            return
        if job is not None and job.state in ('pending', 'extracted', 'stored'):
            job.state, job.last_error, job.completed_at = 'failed', 'background_job_cancelled', now
            job.lease_owner, job.lease_expires_at = None, None
    elif row.resource_kind == 'knowledge_base' and row.resource_id:
        try:
            kb_id = UUID(row.resource_id)
        except ValueError:
            return
        if row.kind == 'knowledge.wiki.index':
            db.execute(update(WikiPageRecord).where(
                WikiPageRecord.kb_id == kb_id, WikiPageRecord.index_state == 'pending',
            ).values(index_state='failed', index_attempts=WikiPageRecord.index_attempts + 1,
                     index_error='后台任务已取消'))
        elif row.kind == 'knowledge.faq.index':
            db.execute(update(FaqEntryRecord).where(
                FaqEntryRecord.kb_id == kb_id, FaqEntryRecord.index_state == 'pending',
            ).values(index_state='failed', index_attempts=FaqEntryRecord.index_attempts + 1,
                     index_error='后台任务已取消'))

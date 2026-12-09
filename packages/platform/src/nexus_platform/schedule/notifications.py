"""Tenant-scoped in-app notification centre (openspec 2026-12-09-automation-platform, phase 2)."""
from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from nexus_core.platform import Principal, new_id, utc_now
from nexus_platform.identity.service import require_membership, require_tenant, resolve_user
from nexus_platform.persistence.models.schedule import NotificationRecord

DEFAULT_LIMIT = 30
MAX_LIMIT = 100


def _serialize(row: NotificationRecord) -> dict[str, Any]:
    return {
        'id': str(row.id),
        'kind': row.kind,
        'title': row.title,
        'body': row.body,
        'link': row.link,
        'source_type': row.source_type,
        'source_id': row.source_id,
        'metadata': row.metadata_json or {},
        'read_at': row.read_at.isoformat() if row.read_at else None,
        'created_at': row.created_at.isoformat(),
    }


def create_notification(
    db: Session,
    *,
    tenant_id: UUID,
    user_id: UUID,
    kind: str,
    title: str,
    body: str = '',
    link: str = '',
    source_type: str = 'automation',
    source_id: str = '',
    metadata: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> NotificationRecord:
    """Append a notification inside the caller's active transaction."""
    row = NotificationRecord(
        id=new_id(),
        tenant_id=tenant_id,
        user_id=user_id,
        kind=kind[:48],
        title=title[:200],
        body=body[:2000],
        link=link[:300],
        source_type=source_type[:32],
        source_id=source_id[:64],
        metadata_json=dict(metadata or {}),
        read_at=None,
        created_at=now or utc_now(),
    )
    db.add(row)
    return row


def list_notifications(
    db: Session,
    principal: Principal,
    tenant_id: UUID,
    *,
    limit: int = DEFAULT_LIMIT,
    unread_only: bool = False,
    cursor: str = '',
) -> dict[str, Any]:
    """Paginated notification list + unread/read counts for the authenticated member."""
    limit = max(1, min(int(limit), MAX_LIMIT))
    cursor_dt: datetime | None = None
    if cursor:
        try:
            text = f'{cursor[:-1]}+00:00' if cursor.endswith('Z') else cursor
            cursor_dt = datetime.fromisoformat(text)
        except ValueError:
            cursor_dt = None
    with db.begin():
        user = resolve_user(db, principal)
        require_tenant(db, tenant_id)
        require_membership(db, tenant_id, user.id)
        base = select(NotificationRecord).where(
            NotificationRecord.tenant_id == tenant_id,
            NotificationRecord.user_id == user.id,
        )
        if unread_only:
            base = base.where(NotificationRecord.read_at.is_(None))
        if cursor_dt is not None:
            base = base.where(NotificationRecord.created_at < cursor_dt)
        rows = db.scalars(base.order_by(NotificationRecord.created_at.desc()).limit(limit + 1)).all()
        has_more = len(rows) > limit
        page_rows = rows[:limit]
        unread = int(db.scalar(select(func.count(NotificationRecord.id)).where(
            NotificationRecord.tenant_id == tenant_id,
            NotificationRecord.user_id == user.id,
            NotificationRecord.read_at.is_(None),
        )) or 0)
        read_count = int(db.scalar(select(func.count(NotificationRecord.id)).where(
            NotificationRecord.tenant_id == tenant_id,
            NotificationRecord.user_id == user.id,
            NotificationRecord.read_at.is_not(None),
        )) or 0)
        next_cursor = page_rows[-1].created_at.isoformat() if has_more and page_rows else ''
        return {
            'items': [_serialize(row) for row in page_rows],
            'pending': [],
            'unread': unread,
            'read_count': read_count,
            'next_cursor': next_cursor,
        }


def mark_read(
    db: Session,
    principal: Principal,
    tenant_id: UUID,
    *,
    ids: list[str] | None = None,
) -> int:
    """Mark specific notifications (or all unread notifications when ``ids`` is empty) as read."""
    now = utc_now()
    parsed_ids: list[UUID] = []
    for raw in ids or []:
        try:
            parsed_ids.append(UUID(str(raw)))
        except ValueError:
            continue
    with db.begin():
        user = resolve_user(db, principal)
        require_tenant(db, tenant_id)
        require_membership(db, tenant_id, user.id)
        stmt = update(NotificationRecord).where(
            NotificationRecord.tenant_id == tenant_id,
            NotificationRecord.user_id == user.id,
            NotificationRecord.read_at.is_(None),
        )
        if parsed_ids:
            stmt = stmt.where(NotificationRecord.id.in_(parsed_ids))
        return int(db.execute(stmt.values(read_at=now)).rowcount or 0)


def clear_read(db: Session, principal: Principal, tenant_id: UUID) -> int:
    """Delete already-read notifications of the caller in this tenant."""
    with db.begin():
        user = resolve_user(db, principal)
        require_tenant(db, tenant_id)
        require_membership(db, tenant_id, user.id)
        result = db.execute(delete(NotificationRecord).where(
            NotificationRecord.tenant_id == tenant_id,
            NotificationRecord.user_id == user.id,
            NotificationRecord.read_at.is_not(None),
        ))
        return int(result.rowcount or 0)

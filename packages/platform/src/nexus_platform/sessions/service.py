from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_core.platform import Principal, new_id, utc_now
from nexus_platform.errors import Conflict, NotFound
from nexus_platform.models.provider_settings import authorize_model
from nexus_platform.agents.access import require_agent_permission
from nexus_platform.identity.service import require_membership, require_tenant, resolve_user
from nexus_platform.orgs.access import is_space_manager
from nexus_platform.persistence.models import AgentRecord, SessionRecord


def create_session(
    session: Session, principal: Principal, tenant_id: UUID, *, agent_id: UUID, title: str = "", kind: str = "chat"
) -> SessionRecord:
    """创建已授权会话并提交；事务内组合请使用 create_session_in_transaction。"""
    with session.begin():
        return create_session_in_transaction(session, principal, tenant_id,
                                             agent_id=agent_id, title=title, kind=kind)


def create_session_in_transaction(
    session: Session, principal: Principal, tenant_id: UUID, *, agent_id: UUID, title: str = "", kind: str = "chat"
) -> SessionRecord:
    """在调用方事务内创建会话，复用成员、智能体和模型授权，不提交事务。

    用于渠道映射等必须与 Session 原子写入的组合操作。调用方必须持有事务；
    校验失败沿用 NotFound、Forbidden、Conflict，不留下部分会话或映射。
    """
    if not session.in_transaction():
        raise RuntimeError("Session creation requires an active transaction")
    now = utc_now()
    user = resolve_user(session, principal)
    require_tenant(session, tenant_id)
    require_membership(session, tenant_id, user.id)
    agent = session.scalar(
        select(AgentRecord).where(
            AgentRecord.tenant_id == tenant_id,
            AgentRecord.id == agent_id,
        )
    )
    if agent is None:
        raise NotFound("Agent not found")
    require_agent_permission(session, tenant_id, user.id, agent, "run")
    if agent.status == "archived":
        raise Conflict("Agent is archived")
    if agent.model_profile_id is None:
        raise Conflict("Agent model profile is unavailable")
    authorize_model(session, tenant_id, user.id, agent.model_profile_id)
    created = SessionRecord(
        id=new_id(), tenant_id=tenant_id, owner_user_id=user.id,
        agent_id=agent.id, runtime_type=agent.runtime_type, kind=kind,
        title=title.strip(), status="active", created_at=now, updated_at=now,
    )
    session.add(created)
    session.flush()
    return created


def list_sessions(
    session: Session, principal: Principal, tenant_id: UUID, *, include_automation: bool = False
) -> list[SessionRecord]:
    with session.begin():
        user = resolve_user(session, principal)
        require_tenant(session, tenant_id)
        require_membership(session, tenant_id, user.id)
        query = select(SessionRecord).where(SessionRecord.tenant_id == tenant_id)
        if not include_automation:
            query = query.where(SessionRecord.kind == "chat")
        if not is_space_manager(session, tenant_id, user.id):
            query = query.where(SessionRecord.owner_user_id == user.id)
        return list(session.scalars(query.order_by(SessionRecord.updated_at.desc())))


def get_session_for_user(session: Session, principal: Principal, tenant_id: UUID, session_id: UUID):
    with session.begin():
        user = resolve_user(session, principal)
        require_tenant(session, tenant_id)
        require_membership(session, tenant_id, user.id)
        query = select(SessionRecord).where(SessionRecord.id == session_id, SessionRecord.tenant_id == tenant_id)
        if not is_space_manager(session, tenant_id, user.id):
            query = query.where(SessionRecord.owner_user_id == user.id)
        row = session.scalar(query)
        if row is None:
            raise NotFound("Session not found")
        return row


def conversation_with_session(session, principal, tenant_id, session_id, *, after_sequence=0, limit=200):
    """Return ``(session_record, messages, latest_run)`` for a session the caller may read."""
    from nexus_platform.persistence.models import MessageRecord, RunRecord
    owner = get_session_for_user(session, principal, tenant_id, session_id)
    with session.begin():
        messages = list(session.scalars(select(MessageRecord).where(
            MessageRecord.session_id == owner.id, MessageRecord.sequence > after_sequence)
            .order_by(MessageRecord.sequence).limit(limit)))
        latest = session.scalar(select(RunRecord).where(RunRecord.session_id == owner.id)
                                .order_by(RunRecord.created_at.desc()).limit(1))
        return owner, messages, latest


def conversation(session, principal, tenant_id, session_id, *, after_sequence=0, limit=200):
    _, messages, latest = conversation_with_session(
        session, principal, tenant_id, session_id, after_sequence=after_sequence, limit=limit
    )
    return messages, latest

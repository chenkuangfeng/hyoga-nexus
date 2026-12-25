"""Shared, short-lived warm data for a conversation or the welcome page."""
from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta
from hashlib import sha256
from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.orm import Session

from nexus_core.platform import Principal, utc_now
from nexus_core.runtime.context import ContextDependency
from nexus_platform.agents.access import require_agent_permission
from nexus_platform.errors import NotFound
from nexus_platform.identity.service import require_membership, require_tenant, resolve_user
from nexus_platform.models.provider_settings import authorize_model
from nexus_platform.persistence.models import AgentRecord, ConversationPreparationRecord, RunRecord, SessionRecord

TTL = timedelta(minutes=10)


def _key(tenant: UUID, user: UUID, agent_id: UUID, session: UUID | None) -> str:
    return sha256(f'{tenant}:{user}:{agent_id}:{session}'.encode()).hexdigest()


def refresh(db: Session, principal: Principal, tenant_id: UUID, *, session_id: UUID | None = None,
            agent_id: UUID | None = None) -> None:
    """Build and publish the latest authorized static preparation in one transaction.

    Existing runs and their snapshots are untouched. The old warm data remains readable until
    the replacement commits. Open requests which finish out of order cannot overwrite new data.
    """
    from nexus_platform.runs.context_catalogs import build_resident_memory, has_skill_catalog
    from nexus_platform.memory.switches import memory_state
    from nexus_platform.skills.service import build_skill_index

    started = utc_now()
    with db.begin():
        user = resolve_user(db, principal)
        require_tenant(db, tenant_id)
        require_membership(db, tenant_id, user.id)
        if session_id is not None:
            session = db.get(SessionRecord, session_id)
            if not session or session.tenant_id != tenant_id or session.owner_user_id != user.id or session.status != 'active':
                raise NotFound('Session not found')
            agent_id = session.agent_id
        agent = db.get(AgentRecord, agent_id) if agent_id is not None else None
        if not agent or agent.tenant_id != tenant_id or agent.status == 'archived':
            raise NotFound('Agent not found')
        require_agent_permission(db, tenant_id, user.id, agent, 'run')
        if agent.runtime_type not in ('native', 'codex'):
            return
        if agent.model_profile_id is None:
            raise NotFound('Model unavailable')
        authorize_model(db, tenant_id, user.id, agent.model_profile_id)

        if agent.runtime_type == "codex":
            from nexus_platform.agents.codex import codex_mode
            if codex_mode(agent.budgets.get("codex")) == "original":
                return

        payload = {}
        if memory_state(db, tenant_id=tenant_id, owner_id=user.id, agent_budgets=agent.budgets).available:
            text, entries, dependencies = build_resident_memory(db, tenant_id, user.id, agent, record_usage=False)
            payload['memory'] = {'text': text, 'entries': entries, 'dependencies': [asdict(d) for d in dependencies]}
        if agent.runtime_type == 'native' and has_skill_catalog(db, agent.id):
            text, dependencies = build_skill_index(db, tenant_id, agent.id, user.id)
            payload['skills'] = {'text': text, 'dependencies': dependencies}

        table = ConversationPreparationRecord.__table__
        dialect = db.get_bind().dialect.name
        if dialect == 'postgresql':
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        db.execute(delete(table).where(table.c.expires_at <= started))
        values = dict(prepared_at=started, expires_at=started + TTL, payload=payload)
        query = insert(table).values(key=_key(tenant_id, user.id, agent.id, session_id),
                                     tenant_id=tenant_id, user_id=user.id, agent_id=agent.id,
                                     session_id=session_id, **values)
        db.execute(query.on_conflict_do_update(index_elements=[table.c.key], set_=values,
                                               where=table.c.prepared_at <= started))


def load(db: Session, run: RunRecord, agent_id: UUID, *, first_run: bool) -> dict:
    """Return only fresh components whose current sources still authorize the real Run."""
    from sqlalchemy import select
    from nexus_platform.runs.context_access import sources_allowed

    keys = [_key(run.tenant_id, run.principal_id, agent_id, run.session_id)]
    if first_run:
        keys.append(_key(run.tenant_id, run.principal_id, agent_id, None))
    records = {row.key: row for row in db.scalars(select(ConversationPreparationRecord).where(
        ConversationPreparationRecord.key.in_(keys), ConversationPreparationRecord.expires_at > utc_now()))}
    for key in keys:
        row = records.get(key)
        if row is not None:
            return {name: part for name, part in row.payload.items()
                    if sources_allowed(db, run, tuple(ContextDependency(**item) for item in part['dependencies']))}
    return {}

"""Explicit model switching via traceable Session branches, preserving GA history continuity."""
from uuid import UUID
from sqlalchemy import select
from nexus_core.platform import new_id, utc_now
from nexus_platform.models.provider_settings import context, authorize_model
from nexus_platform.persistence.models import (
    AgentRecord, ResourceBindingRecord, SessionRecord, MessageRecord, RunRecord,
)
from nexus_platform.authz.resources import authorize_resource
from nexus_platform.authz.audit import audit
from nexus_platform.errors import NotFound, Conflict


def fork(db, principal, tenant_id, session_id, model_profile_id):
    """Atomically fork an owned idle conversation to an authorized model with bound resources.

    Running source sessions cannot branch mid-tool exchange. Every copied result is checked
    against current source grants, and later execution rechecks its original Run as well.
    """
    with db.begin():
        user, _ = context(db, principal, tenant_id)
        source = db.scalar(select(SessionRecord).where(SessionRecord.id == session_id,
            SessionRecord.tenant_id == tenant_id, SessionRecord.owner_user_id == user.id).with_for_update())
        if not source:
            raise NotFound('Session unavailable')
        if db.scalar(select(RunRecord.id).where(RunRecord.session_id == session_id,
                RunRecord.status.in_(['queued', 'running', 'waiting_input', 'waiting_approval']))):
            raise Conflict('Finish or cancel the active Run before branching')
        target = authorize_model(db, tenant_id, user.id, model_profile_id)
        original = db.get(AgentRecord, source.agent_id)
        if not original:
            raise NotFound('Agent unavailable')
        bindings = list(db.scalars(select(ResourceBindingRecord).where(ResourceBindingRecord.agent_id == original.id)))
        for binding in bindings:
            authorize_resource(db, tenant_id, binding.kind, binding.resource_id, source_tenant_id=binding.source_tenant_id,
                resource_version_id=binding.resource_version_id, permission='use')
        now, agent_id, branch_id = utc_now(), new_id(), new_id()
        name = original.name[:110] + ' · ' + target.model_name[:25] + ' · ' + str(agent_id)[-8:]
        agent = AgentRecord(id=agent_id, tenant_id=tenant_id, name=name, description=original.description,
            status='active', ownership='personal', runtime_type=original.runtime_type, instructions=original.instructions,
            model_profile_id=target.id, budgets=original.budgets,
            created_by=user.id, created_at=now, updated_at=now)
        db.add(agent)
        db.flush()
        for binding in bindings:
            db.add(ResourceBindingRecord(id=new_id(), agent_id=agent_id, kind=binding.kind,
                resource_id=binding.resource_id, resource_version_id=binding.resource_version_id,
                source_tenant_id=binding.source_tenant_id, binding_config=binding.binding_config))
        branch = SessionRecord(id=branch_id, tenant_id=tenant_id, owner_user_id=user.id,
            agent_id=agent_id, runtime_type=original.runtime_type, title=(source.title or '对话')[:200] + ' · 模型分支',
            status='active', created_at=now, updated_at=now)
        db.add(branch)
        db.flush()
        from nexus_platform.runs.execution import _history_allowed
        sequence = 0
        for message in db.scalars(select(MessageRecord).where(MessageRecord.session_id == source.id).order_by(MessageRecord.sequence)):
            origin_id = message.runtime_metadata.get('source_run_id') or (str(message.run_id) if message.run_id else None)
            if origin_id:
                run = db.get(RunRecord, UUID(origin_id))
                if not run or run.principal_id != user.id or not _history_allowed(db, run):
                    continue
            sequence += 1
            db.add(MessageRecord(id=new_id(), session_id=branch_id, run_id=None, sequence=sequence,
                role=message.role, content=message.content, created_at=now,
                runtime_metadata=message.runtime_metadata | {'source_session_id': str(source.id),
                    'source_message_id': str(message.id), 'source_run_id': origin_id}))
        from .codex_bindings import prepare_codex_fork_binding
        prepare_codex_fork_binding(db, source=source, branch=branch, is_full_tail_fork=True)
        audit(db, tenant_id, user.id, 'session.model_forked', 'session', str(branch_id),
              {'source_session_id': str(source.id), 'model_profile_id': str(target.id)})
        return {'id': str(branch_id), 'agent_id': str(agent_id), 'title': branch.title}

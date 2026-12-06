"""会话和欢迎页预热复用正式 Run 的授权、工具目录与可观察计时。"""
from datetime import timedelta

from sqlalchemy import select

from nexus_core.platform import utc_now
from nexus_core.runtime import ModelChunk
from nexus_platform.memory.service import create_manual
from nexus_platform.persistence.models import ConversationPreparationRecord, MemoryEntryRecord, RunRecord, RunTrajectoryRecord
from nexus_platform.sessions.preparation import load
from nexus_worker.__main__ import run_once
from test_model_settings import settings_client
from test_native_runtime import FakeModel, stack
from test_platform import database


def test_welcome_preparation_is_consumed_and_reported(settings_client, database):
    client, _, identity, *_ = settings_client
    principal, tenant, session, run, _ = stack(database, ['load_skill'])
    identity[0] = principal
    root = f'/api/v1/tenants/{tenant.id}'
    route = f'{root}/agent-versions/{session.agent_version_id}/prepare'
    assert client.post(route).status_code == 204
    with database() as db:
        entries = list(db.scalars(select(ConversationPreparationRecord)))
        assert len(entries) == 1 and entries[0].session_id is None
        assert db.get(RunRecord, run.id).status == 'queued'

    run_once(database, 'worker', model_factory=lambda _: FakeModel([[ModelChunk('text', text='你好')]]))
    with database() as db:
        request = db.scalar(select(RunTrajectoryRecord).where(RunTrajectoryRecord.run_id == run.id))
        preparation = request.request_snapshot['context_preparation']
        assert sorted(preparation['hits']) == ['memory', 'skills']
        assert preparation['milliseconds'] >= 0


def test_session_refresh_is_scoped_replaces_generation_and_expires(settings_client, database):
    client, _, identity, _, member, _ = settings_client
    principal, tenant, session, run, _ = stack(database)
    identity[0] = principal
    with database() as db:
        create_manual(db, principal, tenant.id, title='回复偏好', kind='preference', content='使用简洁的中文。')
    route = f'/api/v1/tenants/{tenant.id}/sessions/{session.id}/prepare'
    assert client.post(route).status_code == 204
    with database() as db:
        before = db.scalar(select(ConversationPreparationRecord)).prepared_at
    assert client.post(route).status_code == 204
    with database() as db, db.begin():
        row = db.scalar(select(ConversationPreparationRecord))
        assert row.prepared_at > before and row.session_id == session.id
        warmed = load(db, db.get(RunRecord, run.id), session.agent_version_id, first_run=False)
        assert '使用简洁的中文' in warmed['memory']['text']
        memory = db.scalar(select(MemoryEntryRecord))
        assert memory.last_used_at is None
        memory.enabled = False
    with database() as db, db.begin():
        assert not load(db, db.get(RunRecord, run.id), session.agent_version_id, first_run=False)
        db.scalar(select(MemoryEntryRecord)).enabled = True
        row = db.scalar(select(ConversationPreparationRecord))
        row.expires_at = utc_now() - timedelta(seconds=1)
    with database() as db:
        assert not load(db, db.get(RunRecord, run.id), session.agent_version_id, first_run=False)
    identity[0] = member
    assert client.post(route).status_code == 404

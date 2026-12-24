"""Conversation deletion preserves independent content and retries file cleanup safely."""
from datetime import timedelta
from dataclasses import replace

import pytest
from sqlalchemy import select

from nexus_core.platform import Principal, new_id, utc_now
from nexus_core.runtime import RuntimeOutcome
from nexus_platform.errors import Conflict, NotFound
from nexus_platform.persistence.models import (
    ActionApprovalRecord, ArtifactRecord, AuditRecord, MemoryDraftRecord, MemoryEntryRecord,
    MemoryVersionRecord, MessageRecord, OutboxRecord, RunDirectiveRecord, RunRecord, SessionRecord,
)
from nexus_platform.runs.completion import _finish
from nexus_platform.runs.service import create_run
from nexus_platform.sessions.deletion import complete_deletion, deletion_tick, request_deletion
from test_native_runtime import stack
from test_platform import database  # noqa: F401


@pytest.fixture
def storage(tmp_path, monkeypatch):
    from nexus_platform.artifacts import service
    from nexus_sandbox import settings
    root = tmp_path / 'sandbox'
    root.mkdir()
    config = replace(settings.load_config(), workspace_root=str(root))
    monkeypatch.setattr(settings, 'load_config', lambda: config)
    monkeypatch.setattr(service, 'artifacts_root', lambda: root / 'artifacts')
    return root


def artifact(db, root, tenant, session, run, *, deleted=False):
    aid = new_id()
    key = f'{tenant.id}/{aid}'
    path = root / 'artifacts' / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('private output')
    db.add(ArtifactRecord(id=aid, tenant_id=tenant.id, session_id=session.id, run_id=run.id,
        owner_user_id=run.principal_id, name='report.md', path='/outputs/report.md', size=14,
        sha256='a' * 64, mime='text/markdown', storage_key=key, created_at=utc_now(),
        deleted_at=utc_now() if deleted else None))
    return path


def test_deletes_all_artifact_versions_and_workspace(database, storage):
    principal, tenant, session, run, _ = stack(database)
    with database() as db:
        older, _ = create_run(db, principal, tenant.id, session.id, message='older', idempotency_key='older')
    with database() as db, db.begin():
        files = [artifact(db, storage, tenant, session, run),
                 artifact(db, storage, tenant, session, older, deleted=True)]
        db.add(RunDirectiveRecord(id=new_id(), run_id=run.id, principal_id=run.principal_id,
            content='private correction', idempotency_key='correction', created_at=utc_now()))
        db.add(ActionApprovalRecord(id=new_id(), run_id=run.id, tool_call_id='call', tool_name='exec',
            arguments='{}', binding_hash='a', status='pending', created_at=utc_now()))
    with database() as db, db.begin():
        from nexus_platform.workspace_names import resolve_workspace_dirs
        dirs = resolve_workspace_dirs(db, tenant_id=tenant.id, agent_id=session.agent_id,
                                      user_id=run.principal_id, session_id=session.id)
    user_root = storage / 'tenants' / dirs.tenant / 'users' / dirs.user
    work = user_root / 'workspace' / 'sessions' / dirs.session
    (work / 'outputs').mkdir(parents=True)
    (work / 'outputs/report.md').write_text('original output')
    shared = user_root / 'workspace/data'
    shared.mkdir(parents=True)
    (shared / 'keep.txt').write_text('shared')
    with database() as db:
        assert request_deletion(db, principal, tenant.id, session.id, force=True)
    assert all(not path.exists() for path in files)
    assert not work.exists()
    assert (shared / 'keep.txt').exists()
    with database() as db:
        for model in (SessionRecord, RunRecord, MessageRecord, ArtifactRecord, OutboxRecord,
                      RunDirectiveRecord, ActionApprovalRecord):
            assert list(db.scalars(select(model))) == []
        assert any(row.action == 'session.deleted' for row in db.scalars(select(AuditRecord)))
        from nexus_platform.persistence.models.usage import UsageLedgerRecord
        assert sum(row.runs for row in db.scalars(select(UsageLedgerRecord))) == 2


def test_deletion_is_durable_when_file_is_in_use(database, storage, monkeypatch):
    import nexus_platform.sessions.deletion as service
    principal, tenant, session, run, _ = stack(database)
    with database() as db, db.begin():
        path = artifact(db, storage, tenant, session, run)
    remove = service._remove_files
    monkeypatch.setattr(service, '_remove_files', lambda *_: (_ for _ in ()).throw(PermissionError('busy')))
    with database() as db:
        assert not request_deletion(db, principal, tenant.id, session.id, force=True)
    with database() as db:
        assert db.get(SessionRecord, session.id).status == 'deleting'
        assert db.scalar(select(ArtifactRecord)) is not None
    assert path.exists()
    with database() as db:
        with pytest.raises(Conflict):
            create_run(db, principal, tenant.id, session.id, message='late', idempotency_key='late')
    monkeypatch.setattr(service, '_remove_files', remove)
    assert deletion_tick(database)
    assert not path.exists()
    with database() as db:
        assert complete_deletion(db, session.id)


def test_waits_for_live_execution_and_fences_expired_execution(database, storage):
    from nexus_platform.persistence.models.channel import AgentChannelRecord, ChannelDeliveryRecord
    principal, tenant, session, run, _ = stack(database)
    with database() as db, db.begin():
        channel_id = new_id()
        db.add(AgentChannelRecord(id=channel_id, tenant_id=tenant.id,
            agent_id=session.agent_id,
            owner_user_id=run.principal_id, kind='wecom_bot', name='Test', status='active',
            created_at=utc_now(), updated_at=utc_now()))
        db.flush()
        db.add(ChannelDeliveryRecord(run_id=run.id, channel_id=channel_id, conversation='chat',
            recipient='recipient', status='pending', created_at=utc_now(), updated_at=utc_now()))
        row = db.get(RunRecord, run.id)
        row.status, row.lease_owner, row.lease_until = 'running', 'old-worker', utc_now() + timedelta(seconds=60)
    with database() as db:
        assert not request_deletion(db, principal, tenant.id, session.id, force=True)
    with database() as db, db.begin():
        row = db.get(RunRecord, run.id)
        assert row.status == 'running' and row.cancel_requested_at is not None
        assert db.get(ChannelDeliveryRecord, run.id) is None
        row.lease_until = utc_now() - timedelta(seconds=1)
    assert deletion_tick(database)
    with database() as db:
        assert db.get(SessionRecord, session.id) is None


def test_published_memory_survives_without_restricting_run_deletion(database, storage):
    principal, tenant, session, run, _ = stack(database)
    draft_id, entry_id = new_id(), new_id()
    with database() as db, db.begin():
        db.add(MemoryDraftRecord(id=draft_id, tenant_id=tenant.id, source_run_id=run.id,
            kind='fact', scope='private', diff='keep fact', status='published', created_at=utc_now()))
        db.add(MemoryEntryRecord(id=entry_id, tenant_id=tenant.id, owner_user_id=run.principal_id,
            kind='fact', title='Keep', current_version=1, created_at=utc_now()))
        db.flush()
        db.add(MemoryVersionRecord(entry_id=entry_id, version=1, content='keep fact',
            source_run_id=run.id, source_draft_id=draft_id, reviewed_by=run.principal_id, created_at=utc_now()))
    with database() as db:
        assert request_deletion(db, principal, tenant.id, session.id, force=True)
    with database() as db:
        assert db.get(MemoryEntryRecord, entry_id) is not None
        assert db.get(MemoryDraftRecord, draft_id).source_run_id is None
        assert db.get(MemoryVersionRecord, (entry_id, 1)).source_run_id is None


def test_owner_and_force_are_required(database, storage):
    principal, tenant, session, run, _ = stack(database)
    with database() as db:
        with pytest.raises(Conflict):
            request_deletion(db, principal, tenant.id, session.id)
    with database() as db:
        with pytest.raises(NotFound):
            request_deletion(db, Principal('stranger', 'test'), tenant.id, session.id, force=True)
    with database() as db:
        assert db.get(SessionRecord, session.id).status == 'active'


def test_deleting_session_rejects_late_artifact_registration(database, storage):
    from nexus_platform.artifacts.service import register_run_outputs
    principal, tenant, session, run, _ = stack(database)
    with database() as db, db.begin():
        db.get(SessionRecord, session.id).status = 'deleting'
    output = storage / 'late.md'
    output.write_text('late')
    with database() as db:
        assert register_run_outputs(db, tenant_id=tenant.id, session_id=session.id, run_id=run.id,
            owner_user_id=run.principal_id, files=[('/outputs/late.md', output, 4)])['registered'] == []
    assert not (storage / 'artifacts').exists()


def test_api_returns_pending_until_execution_stops(database, storage):
    from fastapi.testclient import TestClient
    from nexus_api.main import app
    from nexus_api.dependencies.platform import get_database_session, get_principal
    principal, tenant, session, run, _ = stack(database)
    with database() as db, db.begin():
        row = db.get(RunRecord, run.id)
        row.status, row.lease_owner, row.lease_until = 'running', 'worker', utc_now() + timedelta(seconds=60)
    def session_dependency():
        with database() as db:
            yield db
    app.dependency_overrides[get_database_session] = session_dependency
    app.dependency_overrides[get_principal] = lambda: principal
    try:
        with TestClient(app) as client:
            url = f'/api/v1/tenants/{tenant.id}/sessions/{session.id}'
            assert client.delete(url).status_code == 409
            response = client.delete(url + '?force=true')
            assert response.status_code == 202 and response.json() == {'status': 'deleting'}
            with database() as db, db.begin():
                _finish(db, db.get(RunRecord, run.id), RuntimeOutcome('cancelled', 'cancelled'))
            assert client.delete(url + '?force=true').status_code == 204
            missing = client.delete(url + '?force=true')
            assert missing.status_code == 404 and missing.json()['error']['code'] == 'session_unavailable'
    finally:
        app.dependency_overrides.clear()


# The real worker test uses a file DB, as concurrent threads must own separate connections.
from test_worker_concurrency import file_database  # noqa: E402,F401


def test_live_worker_closes_model_before_files_are_removed(file_database, storage):
    from test_worker_concurrency import SlowModel, drive
    principal, tenant, session, run, _ = stack(file_database)
    model = SlowModel(30)
    requested = False
    def done():
        nonlocal requested
        with file_database() as db:
            row = db.get(RunRecord, run.id)
            running = row is not None and row.status == 'running'
        if running and not requested:
            with file_database() as db:
                assert not request_deletion(db, principal, tenant.id, session.id, force=True)
            requested = True
        deletion_tick(file_database)
        with file_database() as db:
            gone = db.get(SessionRecord, session.id) is None
        if gone:
            assert model.closed
        return gone
    drive(file_database, [run], lambda _: model, max_runs=1, until=done)
    assert requested and done()


def test_cleanup_lock_and_symlink_boundary_are_safe(database, storage):
    from nexus_sandbox import leases
    principal, tenant, session, run, _ = stack(database)
    with leases.mutation(storage, leases.session_name(str(tenant.id), str(session.id))):
        with database() as db:
            assert not request_deletion(db, principal, tenant.id, session.id, force=True)
    outside = storage.parent / 'outside'
    outside.mkdir()
    secret = outside / 'keep.txt'
    secret.write_text('not an artifact')
    (storage / 'artifacts').mkdir()
    (storage / 'artifacts' / str(tenant.id)).symlink_to(outside, target_is_directory=True)
    with database() as db, db.begin():
        db.add(ArtifactRecord(id=new_id(), tenant_id=tenant.id, session_id=session.id, run_id=run.id,
            owner_user_id=run.principal_id, name='keep.txt', path='/outputs/keep.txt', size=15,
            sha256='a' * 64, mime='text/plain', storage_key=f'{tenant.id}/keep.txt', created_at=utc_now()))
    assert not deletion_tick(database)
    assert secret.read_text() == 'not an artifact'
    with database() as db:
        assert db.get(SessionRecord, session.id).status == 'deleting'


def test_rechecks_a_renewed_lease_instead_of_using_cached_run(database, storage, monkeypatch):
    import nexus_platform.sessions.deletion as service
    principal, tenant, session, run, _ = stack(database)
    with database() as db, db.begin():
        row = db.get(RunRecord, run.id)
        row.status, row.lease_owner, row.lease_until = 'running', 'worker', utc_now() - timedelta(seconds=1)
    complete = service.complete_deletion
    def renewed(db, sid):
        with database() as other, other.begin():
            other.get(RunRecord, run.id).lease_until = utc_now() + timedelta(seconds=60)
        return complete(db, sid)
    monkeypatch.setattr(service, 'complete_deletion', renewed)
    with database() as db:
        assert not request_deletion(db, principal, tenant.id, session.id, force=True)
    with database() as db:
        assert db.get(RunRecord, run.id).status == 'running'


def test_revoked_member_reclaims_only_their_user_root(database, storage):
    """成员回收不依赖任何智能体目录，重复处理安全，保留同空间的其他资源。"""
    from nexus_core.platform import TenantRole
    from nexus_core.workspace import user_root
    from nexus_platform.identity.service import resolve_user
    from nexus_platform.persistence.models import TenantRecord
    from nexus_platform.tenants.service import add_member, create_tenant, remove_member, reap_member_workspace
    from nexus_platform.workspace_names import ensure_tenant_dir, ensure_user_dir

    owner, member = (Principal(id=name, issuer="test") for name in ("owner", "member"))
    with database() as db:
        tenant = create_tenant(db, owner, "Shared space")
        membership = add_member(db, owner, tenant.id, member, TenantRole.CONTRIBUTOR)
        with db.begin():
            space = ensure_tenant_dir(db, db.get(TenantRecord, tenant.id))
            target = user_root(storage, space, ensure_user_dir(db, resolve_user(db, member)))
            other = user_root(storage, space, ensure_user_dir(db, resolve_user(db, owner)))
        shared = storage / "tenants" / space / "skills"
        for directory in (target / "runtime/.codex", target / "workspace/data", other / "workspace/home", shared):
            directory.mkdir(parents=True)
        assert not reap_member_workspace(db, tenant.id, membership.user_id)
        assert target.is_dir()
        remove_member(db, owner, tenant.id, membership.user_id)
        assert not target.exists()
        assert not reap_member_workspace(db, tenant.id, membership.user_id)
        assert other.is_dir() and shared.is_dir()


def test_batch_delete_mixed_states_isolation_and_bounds(database, storage):
    from fastapi.testclient import TestClient
    from nexus_api.dependencies.platform import get_database_session, get_principal
    from nexus_api.main import app
    from nexus_core.platform import TenantRole
    from nexus_platform.agents.service import create_agent
    from nexus_platform.models.service import create_model_profile
    from nexus_platform.sessions.service import create_session
    from nexus_platform.tenants.service import add_member, create_tenant

    principal, tenant, running_session, running_run, _ = stack(database)
    other_member = Principal(id="other-member", issuer="test")
    stranger = Principal(id="stranger", issuer="test")
    with database() as db:
        idle_session = create_session(db, principal, tenant.id, agent_id=running_session.agent_id, title="Idle")
        second_idle = create_session(db, principal, tenant.id, agent_id=running_session.agent_id, title="Idle 2")
        other_membership = add_member(db, principal, tenant.id, other_member, TenantRole.CONTRIBUTOR)
        other_tenant = create_tenant(db, principal, "Second space")
        other_profile = create_model_profile(
            db, principal, other_tenant.id, name="m2", provider="openai", model_name="gpt-test",
            options={}, credential_reference_id=None,
        )
        other_agent = create_agent(
            db, principal, other_tenant.id, name="Other Agent", description="",
            runtime_type="native", instructions="", model_profile_id=other_profile.id,
            budgets={}, bindings=[],
        )
        cross_session = create_session(db, principal, other_tenant.id, agent_id=other_agent.id, title="Cross tenant")
        cross_session_id = cross_session.id
        with db.begin():
            row = db.get(RunRecord, running_run.id)
            row.status = "running"
            row.lease_owner = "worker"
            row.lease_until = utc_now() + timedelta(seconds=60)
            other_session = SessionRecord(
                id=new_id(),
                tenant_id=tenant.id,
                owner_user_id=other_membership.user_id,
                agent_id=running_session.agent_id,
                runtime_type="native",
                title="Other",
                status="active",
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            db.add(other_session)

    def session_dependency():
        with database() as db:
            yield db

    who = [principal]
    app.dependency_overrides[get_database_session] = session_dependency
    app.dependency_overrides[get_principal] = lambda: who[0]
    try:
        with TestClient(app) as client:
            url = f"/api/v1/tenants/{tenant.id}/sessions/batch-delete"
            missing_id = new_id()

            # Validation bounds: 0 items and >50 items rejected with 422.
            assert client.post(url, json={"session_ids": []}).status_code == 422
            assert client.post(url, json={"session_ids": [str(new_id()) for _ in range(51)]}).status_code == 422

            # Non-member rejected upfront.
            who[0] = stranger
            assert client.post(url, json={"session_ids": [str(idle_session.id)]}).status_code == 404
            who[0] = principal

            # force=False rejects running session into failed while deleting idle session independently.
            non_force = client.post(url, json={
                "session_ids": [str(second_idle.id), str(running_session.id)],
                "force": False,
            })
            assert non_force.status_code == 200, non_force.text
            nf_body = non_force.json()
            assert nf_body["deleted"] == [str(second_idle.id)]
            assert nf_body["pending"] == []
            assert len(nf_body["failed"]) == 1
            assert nf_body["failed"][0]["session_id"] == str(running_session.id)
            assert nf_body["failed"][0]["code"] == "conflict"

            # Mixed batch with duplicates, running, non-owner, cross-tenant, and missing.
            mixed = client.post(url, json={
                "session_ids": [
                    str(idle_session.id),
                    str(idle_session.id),
                    str(running_session.id),
                    str(other_session.id),
                    str(cross_session_id),
                    str(missing_id),
                ],
                "force": True,
            })
            assert mixed.status_code == 200, mixed.text
            body = mixed.json()
            assert body["deleted"] == [str(idle_session.id)]
            assert body["pending"] == [str(running_session.id)]
            assert [item["session_id"] for item in body["failed"]] == [
                str(other_session.id),
                str(cross_session_id),
                str(missing_id),
            ]
            assert {item["code"] for item in body["failed"]} == {"session_unavailable"}

        with database() as db:
            assert db.get(SessionRecord, idle_session.id) is None
            assert db.get(SessionRecord, second_idle.id) is None
            assert db.get(SessionRecord, running_session.id).status == "deleting"
            assert db.get(SessionRecord, other_session.id).status == "active"
            assert db.get(SessionRecord, cross_session_id).status == "active"
    finally:
        app.dependency_overrides.clear()

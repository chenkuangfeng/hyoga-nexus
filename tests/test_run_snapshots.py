"""Versioned run_snapshots for approval suspension and resume (roadmap 2.8, 3.16)."""
import pytest
from sqlalchemy import select

from nexus_core.runtime import ModelChunk, ToolDefinition, ToolResult
from nexus_platform.persistence.models import ActionApprovalRecord, RunRecord, RunSnapshotRecord
from nexus_platform.runs import approvals, snapshots
from nexus_tools.registry import RegisteredTool, ToolRegistry
from nexus_worker.__main__ import run_once

from test_model_settings import settings_client  # noqa: F401 (pytest fixture)
from test_native_runtime import FakeModel, call, run_row, stack
from test_platform import database  # noqa: F401 (pytest fixture)


def _registry(invoked):
    async def write(arguments, context):
        invoked.append(arguments['text'])
        return ToolResult('written')

    def factory(store):
        tools = ToolRegistry()
        tools.register(
            RegisteredTool(
                ToolDefinition(
                    'write',
                    'W',
                    {'type': 'object', 'properties': {'text': {'type': 'string'}}, 'required': ['text']},
                    side_effects=True,
                    requires_approval=True,
                    risk='write',
                ),
                write,
                lambda r: r.data,
            )
        )
        return tools

    return factory


def test_snapshot_codec_rejects_invalid_payloads_and_unknown_versions():
    with pytest.raises(snapshots.InvalidRunSnapshot):
        snapshots.validate(['not', 'a', 'dict'])
    with pytest.raises(snapshots.InvalidRunSnapshot):
        snapshots.validate({'bad': float('nan')})
    with pytest.raises(snapshots.InvalidRunSnapshot):
        snapshots.validate({'big': 'x' * (snapshots.MAX_RUN_SNAPSHOT_BYTES + 1)})

    with pytest.raises(snapshots.UnknownRunSnapshotVersion):
        snapshots.decode(999, {'turns': 1})
    with pytest.raises(snapshots.UnknownRunSnapshotVersion):
        snapshots.decode(None, {'turns': 1})

    decoded = snapshots.decode(snapshots.RUN_SNAPSHOT_VERSION, {'turns': 2, 'state': {'pending_calls': []}})
    assert decoded['turns'] == 2


def test_waiting_approval_records_versioned_snapshot_and_resumes(settings_client, database):  # noqa: F811
    client, _, identity, *_ = settings_client
    principal, tenant, session, run, _ = stack(database, ['write'])
    identity[0] = principal
    invoked = []
    root = f'/api/v1/tenants/{tenant.id}'

    run_once(
        database,
        'worker',
        model_factory=lambda _: FakeModel([[call('write', '{"text": "hello"}')]]),
        registry_factory=_registry(invoked),
    )
    assert run_row(database, run.id).status == 'waiting_approval'

    with database() as db:
        run_obj = db.get(RunRecord, run.id)
        approval = db.scalar(select(ActionApprovalRecord).where(ActionApprovalRecord.run_id == run.id))
        snap = snapshots.latest_for_run(db, run.id)
        assert snap is not None
        assert snap.snapshot_version == snapshots.RUN_SNAPSHOT_VERSION
        assert snap.binding_hash == approvals.binding_hash(run_obj)
        assert snap.approval_id == approval.id
        assert snap.progress['state']['pending_calls'][0]['name'] == 'write'

    pending = client.get(f'{root}/native/runs/{run.id}/approvals').json()
    res = client.post(f'{root}/native/runs/{run.id}/approvals/{pending[0]["id"]}', json={'approve': True})
    assert res.status_code == 200, res.text

    run_once(
        database,
        'worker',
        model_factory=lambda _: FakeModel([[ModelChunk('text', text='done')]]),
        registry_factory=_registry(invoked),
    )
    assert run_row(database, run.id).status == 'completed'
    assert invoked == ['hello']


def test_resume_refuses_unknown_snapshot_version(settings_client, database):  # noqa: F811
    client, _, identity, *_ = settings_client
    principal, tenant, session, run, _ = stack(database, ['write'])
    identity[0] = principal
    invoked = []
    root = f'/api/v1/tenants/{tenant.id}'

    run_once(
        database,
        'worker',
        model_factory=lambda _: FakeModel([[call('write', '{"text": "v-bad"}')]]),
        registry_factory=_registry(invoked),
    )
    assert run_row(database, run.id).status == 'waiting_approval'

    with database.begin() as db:
        snap = snapshots.latest_for_run(db, run.id)
        assert snap is not None
        snap.snapshot_version = 999

    pending = client.get(f'{root}/native/runs/{run.id}/approvals').json()
    assert client.post(f'{root}/native/runs/{run.id}/approvals/{pending[0]["id"]}', json={'approve': True}).status_code == 200

    run_once(
        database,
        'worker',
        model_factory=lambda _: FakeModel([[ModelChunk('text', text='should not run')]]),
        registry_factory=_registry(invoked),
    )
    failed = run_row(database, run.id)
    assert failed.status == 'failed'
    assert failed.error_code == 'unknown_run_snapshot_version'
    assert invoked == []


def test_resume_refuses_binding_hash_mismatch(settings_client, database):  # noqa: F811
    client, _, identity, *_ = settings_client
    principal, tenant, session, run, _ = stack(database, ['write'])
    identity[0] = principal
    invoked = []
    root = f'/api/v1/tenants/{tenant.id}'

    run_once(
        database,
        'worker',
        model_factory=lambda _: FakeModel([[call('write', '{"text": "cfg-bad"}')]]),
        registry_factory=_registry(invoked),
    )
    assert run_row(database, run.id).status == 'waiting_approval'

    with database.begin() as db:
        snap = snapshots.latest_for_run(db, run.id)
        assert snap is not None
        snap.binding_hash = '0' * 64

    pending = client.get(f'{root}/native/runs/{run.id}/approvals').json()
    assert client.post(f'{root}/native/runs/{run.id}/approvals/{pending[0]["id"]}', json={'approve': True}).status_code == 200

    run_once(
        database,
        'worker',
        model_factory=lambda _: FakeModel([[ModelChunk('text', text='should not run')]]),
        registry_factory=_registry(invoked),
    )
    failed = run_row(database, run.id)
    assert failed.status == 'failed'
    assert failed.error_code == 'run_snapshot_config_changed'
    assert invoked == []

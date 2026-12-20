"""Shared runtime contract suite verifying terminal & event parity across Native and Codex (roadmap 4 & 7.1)."""
from __future__ import annotations

import asyncio
from uuid import UUID

import pytest
from sqlalchemy import select

from nexus_core.platform import Principal
from nexus_core.runtime import ModelChunk, ToolDefinition, ToolResult
from nexus_platform.agents.service import create_agent
from nexus_platform.authz.resources import register_resource
from nexus_platform.configuration import CodexSettings
from nexus_platform.models.credentials import create_credential_reference
from nexus_platform.models.service import create_model_profile
from nexus_platform.persistence.models import MessageRecord, OutboxRecord, RunRecord, ToolInvocationRecord
from nexus_platform.runs import approvals
from nexus_platform.runs.bus import install_channels
from nexus_platform.runs.bus.config import RunEventSettings
from nexus_platform.runs.service import claim_next, create_run, list_events, request_cancel
from nexus_platform.sessions.service import create_session
from nexus_platform.tenants.service import create_tenant
from nexus_tools.registry import RegisteredTool, ToolRegistry
from nexus_worker.native import execute_native
from test_codex_runtime import StaticCredentialResolver, database, fake_codex_env  # noqa: F401
from test_native_runtime import FakeModel, call


def _setup_runtime_case(factory, runtime_kind: str, *, max_seconds: float = 30.0):
    principal = Principal(f"contract-{runtime_kind}", "test")
    tool_names = ("exec_command",) if runtime_kind == "native" else ()
    with factory() as db:
        tenant = create_tenant(db, principal, f"Contract-{runtime_kind}")
        with db.begin():
            for name in tool_names:
                register_resource(db, tenant_id=tenant.id, kind="tool", resource_id=name, version_id="v1")
        cred = create_credential_reference(
            db, principal, tenant.id, backend="environment", handle="env://OPENAI_API_KEY"
        )
        model = create_model_profile(
            db,
            principal,
            tenant.id,
            name="m",
            provider="openai",
            model_name="gpt-5",
            credential_reference_id=cred.id,
            options={"protocol": "openai_responses"},
        )
        agent = create_agent(
            db,
            principal,
            tenant.id,
            name=f"Agent-{runtime_kind}",
            description="",
            runtime_type=runtime_kind,
            instructions="Follow contract.",
            model_profile_id=model.id,
            budgets={"max_seconds": max_seconds, "max_tokens": 100000},
            bindings=[
                {
                    "kind": "tool",
                    "resource_id": name,
                    "resource_version_id": "v1",
                    "source_tenant_id": str(tenant.id),
                    "config": {},
                }
                for name in tool_names
            ],
        )
        session = create_session(db, principal, tenant.id, agent_id=agent.id)
    return principal, tenant, session


def _native_exec_registry(*, requires_approval: bool = False):
    async def handler(arguments, context):
        return ToolResult("1 passed\n")

    def factory(store):
        reg = ToolRegistry()
        reg.register(
            RegisteredTool(
                ToolDefinition(
                    "exec_command",
                    "Run command",
                    {"type": "object", "properties": {"command": {"type": "string"}}},
                    side_effects=True,
                    requires_approval=requires_approval,
                    risk="write",
                ),
                handler,
                lambda r: r.data,
            )
        )
        return reg

    return factory


@pytest.mark.parametrize("runtime_kind", ["native", "codex"])
def test_contract_streaming_text_and_tool_completion(runtime_kind, database, fake_codex_env):  # noqa: F811
    codex_bin, set_scenario, _, _ = fake_codex_env
    principal, tenant, session = _setup_runtime_case(database, runtime_kind)
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="Run check", idempotency_key=f"ok-{runtime_kind}")
        run_id = run.id
        task_id = claim_next(db, "contract-worker")

    if runtime_kind == "native":
        model = FakeModel([
            [call("exec_command", '{"command": "ls -la"}')],
            [ModelChunk("text", text="Contract "), ModelChunk("text", text="passed.")],
        ])
        asyncio.run(
            execute_native(
                database,
                task_id,
                "contract-worker",
                model_factory=lambda _: model,
                registry_factory=_native_exec_registry(),
            )
        )
    else:
        set_scenario(answer="Contract passed.", emit_tools=True)
        asyncio.run(
            execute_native(
                database,
                task_id,
                "contract-worker",
                resolver=StaticCredentialResolver(),
                codex_settings_override=CodexSettings(enabled=True, custom_mode=True, prompt_profile="0.178.0", codex_bin=str(codex_bin)),
            )
        )

    with database() as db:
        finished = db.get(RunRecord, run_id)
        assert finished.status == "completed"
        msgs = list(
            db.scalars(
                select(MessageRecord).where(MessageRecord.session_id == session.id).order_by(MessageRecord.sequence)
            )
        )
        assert msgs[-1].role == "assistant" and msgs[-1].content == "Contract passed."
    with database() as db:
        events = [e.event_type for e in list_events(db, principal, tenant.id, run_id, 0)]
        assert events[0] == "run.queued"
        assert "run.started" in events
        assert "tool.started" in events and "tool.completed" in events
        assert events[-1] == "run.completed"


@pytest.mark.parametrize("runtime_kind", ["native", "codex"])
def test_contract_approval_rejection_parity(runtime_kind, database, fake_codex_env):  # noqa: F811
    install_channels(database, RunEventSettings(backend="memory"))
    codex_bin, set_scenario, _, _ = fake_codex_env
    principal, tenant, session = _setup_runtime_case(database, runtime_kind)
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="Needs approval", idempotency_key=f"rej-{runtime_kind}")
        run_id = run.id
        task_id = claim_next(db, "contract-worker")

    if runtime_kind == "native":
        asyncio.run(
            execute_native(
                database,
                task_id,
                "contract-worker",
                model_factory=lambda _: FakeModel([[call("exec_command", '{"command": "pytest"}')]]),
                registry_factory=_native_exec_registry(requires_approval=True),
            )
        )
        with database() as db:
            assert db.get(RunRecord, run_id).status == "waiting_approval"
        with database() as db:
            pending = approvals.list_pending(db, principal, tenant.id, run_id)
        with database() as db:
            approvals.resolve(db, principal, tenant.id, run_id, UUID(pending[0]["id"]), False)
        with database() as db:
            resumed_task_id = claim_next(db, "contract-worker")
        asyncio.run(
            execute_native(
                database,
                resumed_task_id,
                "contract-worker",
                model_factory=lambda _: FakeModel([[ModelChunk("text", text="Action was declined; stopping safely.")]]),
                registry_factory=_native_exec_registry(requires_approval=True),
            )
        )
    else:
        set_scenario(mode="approval_command", command="pytest")

        async def _drive_codex_rejection():
            worker = asyncio.create_task(
                execute_native(
                    database,
                    task_id,
                    "contract-worker",
                    resolver=StaticCredentialResolver(),
                    codex_settings_override=CodexSettings(enabled=True, custom_mode=True, prompt_profile="0.178.0", codex_bin=str(codex_bin)),
                )
            )
            for _ in range(80):
                with database() as db:
                    waiting = db.get(RunRecord, run_id).status == "waiting_approval"
                if waiting:
                    with database() as db:
                        pending = approvals.list_pending(db, principal, tenant.id, run_id)
                    with database() as db:
                        approvals.resolve(db, principal, tenant.id, run_id, UUID(pending[0]["id"]), False)
                    break
                await asyncio.sleep(0.05)
            await asyncio.wait_for(worker, timeout=10.0)

        asyncio.run(_drive_codex_rejection())

    with database() as db:
        row = db.get(RunRecord, run_id)
        assert row.status == "completed"
        inv = db.scalar(select(ToolInvocationRecord).where(ToolInvocationRecord.run_id == run_id))
        if inv is not None:
            assert inv.error_code == "tool_approval_rejected"
    with database() as db:
        events = [e.event_type for e in list_events(db, principal, tenant.id, run_id, 0)]
        assert "approval.requested" in events and "approval.resolved" in events and events[-1] == "run.completed"


@pytest.mark.parametrize("runtime_kind", ["native", "codex"])
def test_contract_cancellation_and_timeout_parity(runtime_kind, database, fake_codex_env):  # noqa: F811
    install_channels(database, RunEventSettings(backend="memory"))
    codex_bin, set_scenario, read_state, _ = fake_codex_env

    # 1. Cancellation parity -> `cancelled`
    principal, tenant, session = _setup_runtime_case(database, runtime_kind)
    with database() as db:
        run_c, _ = create_run(db, principal, tenant.id, session.id, message="Cancel me", idempotency_key=f"can-{runtime_kind}")
        run_c_id = run_c.id
        task_c = claim_next(db, "contract-worker")

    native_started = asyncio.Event()

    async def _slow_native_stream():
        native_started.set()
        yield ModelChunk("text", text="working...")
        await asyncio.sleep(5.0)

    async def _drive_cancel():
        if runtime_kind == "native":
            worker = asyncio.create_task(
                execute_native(
                    database,
                    task_c,
                    "contract-worker",
                    model_factory=lambda _: FakeModel([_slow_native_stream]),
                )
            )
        else:
            set_scenario(mode="wait_for_interrupt")
            worker = asyncio.create_task(
                execute_native(
                    database,
                    task_c,
                    "contract-worker",
                    resolver=StaticCredentialResolver(),
                    codex_settings_override=CodexSettings(enabled=True, custom_mode=True, prompt_profile="0.178.0", codex_bin=str(codex_bin)),
                )
            )
        # 两端均等待模型执行，避免将准备阶段的数据库事务误当作执行中取消。
        async with asyncio.timeout(10):
            if runtime_kind == "native":
                await native_started.wait()
            else:
                while not read_state().get("waiting_for_interrupt"):
                    await asyncio.sleep(0.02)
        with database() as db:
            request_cancel(db, principal, tenant.id, run_c_id)
        await asyncio.wait_for(worker, timeout=10.0)

    asyncio.run(_drive_cancel())
    with database() as db:
        assert db.get(RunRecord, run_c_id).status == "cancelled"

    # 2. Active budget timeout parity -> `failed` with `budget_exhausted` (reason=`max_seconds`)
    p2, t2, s2 = _setup_runtime_case(database, runtime_kind, max_seconds=1.0)
    with database() as db:
        run_t, _ = create_run(db, p2, t2.id, s2.id, message="Timeout me", idempotency_key=f"to-{runtime_kind}")
        run_t_id = run_t.id
        task_t = None
        while True:
            claimed = claim_next(db, "contract-worker")
            assert claimed is not None
            outbox_row = db.get(OutboxRecord, claimed)
            if outbox_row.run_id == run_t_id:
                task_t = claimed
                break
            outbox_row.completed_at = run_t.created_at
            db.commit()

    if runtime_kind == "native":
        asyncio.run(
            execute_native(
                database,
                task_t,
                "contract-worker",
                model_factory=lambda _: FakeModel([_slow_native_stream]),
            )
        )
    else:
        set_scenario(mode="slow_timeout")
        asyncio.run(
            execute_native(
                database,
                task_t,
                "contract-worker",
                resolver=StaticCredentialResolver(),
                codex_settings_override=CodexSettings(enabled=True, custom_mode=True, prompt_profile="0.178.0", codex_bin=str(codex_bin)),
            )
        )

    with database() as db:
        timed_out = db.get(RunRecord, run_t_id)
        assert timed_out.status == "failed"
        assert timed_out.error_code == "budget_exhausted"
        assert timed_out.error_details.get("reason") == "max_seconds"

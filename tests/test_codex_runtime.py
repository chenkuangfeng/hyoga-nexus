"""Fake ``codex app-server`` subprocess fixture and end-to-end tests for roadmap step 4."""
from __future__ import annotations

import asyncio
import json
import os
import platform
import stat
import sys
import textwrap
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from nexus_api.dependencies.platform import get_database_session, get_principal
from nexus_api.main import app
from nexus_core.platform import Principal, new_id, utc_now
from nexus_platform.agents.service import create_agent
from nexus_platform.authz.resources import register_resource
from nexus_platform.configuration import CodexSettings
from nexus_platform.errors import InvalidConfiguration
from nexus_platform.mcp.http import endpoint_app
from nexus_platform.models.credentials import create_credential_reference
from nexus_platform.models.ports import CredentialLease
from nexus_platform.models.service import create_model_profile
from nexus_platform.persistence.models import (
    ArtifactRecord,
    AuditRecord,
    Base,
    MessageRecord,
    OutboxRecord,
    RunRecord,
    RunTrajectoryRecord,
    RuntimeSessionBindingRecord,
    SkillRecord,
    SkillVersionRecord,
    ToolInvocationRecord,
)
from nexus_platform.identity.service import resolve_user
from nexus_platform.runs import approvals
from nexus_platform.runs.bus import install_channels
from nexus_platform.runs.bus.config import RunEventSettings
from nexus_platform.runs.service import claim_next, create_run, list_events, request_cancel
from nexus_platform.sessions.actions import fork_at_message, rewind_to_message
from nexus_platform.sessions.service import create_session
from nexus_platform.tenants.service import create_tenant
from nexus_runtimes.adapters.codex import (
    build_clean_env,
    probe_codex_cli_sync,
    probe_codex_runtime,
    redact_diagnostic_text,
)
from nexus_worker.native import execute_native


@pytest.fixture
def database(tmp_path: Path):
    """File-backed WAL SQLite sessionmaker safe for concurrent event-loop + worker thread sessions."""
    db_path = tmp_path / "codex_platform.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    yield factory
    engine.dispose()


FAKE_CODEX_SCRIPT = textwrap.dedent(
    '''\
    #!/usr/bin/env python3
    """Deterministic fake `codex` CLI speaking `--version` and `app-server --listen stdio://`."""
    import json
    import os
    import pathlib
    import sys
    import time

    SCENARIO_FILE = os.environ.get("FAKE_CODEX_SCENARIO_FILE", "")
    STATE_FILE = os.environ.get("FAKE_CODEX_STATE_FILE", "")

    def load_state():
        if STATE_FILE and os.path.exists(STATE_FILE):
            return json.loads(pathlib.Path(STATE_FILE).read_text("utf-8"))
        return {"calls": [], "overload_remaining": 0, "next_thread_num": 1}

    def save_state(state):
        if STATE_FILE:
            pending = pathlib.Path(STATE_FILE + ".tmp")
            pending.write_text(json.dumps(state), "utf-8")
            pending.replace(STATE_FILE)

    def load_scenario():
        if SCENARIO_FILE and os.path.exists(SCENARIO_FILE):
            return json.loads(pathlib.Path(SCENARIO_FILE).read_text("utf-8"))
        return {}

    scenario = load_scenario()
    version_str = scenario.get("version", "codex-cli 0.167.2")

    if "--version" in sys.argv or "-V" in sys.argv:
        print(version_str, flush=True)
        sys.exit(0)

    if "app-server" not in sys.argv:
        sys.exit(2)

    def send(obj):
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\\n")
        sys.stdout.flush()

    def read_msg():
        line = sys.stdin.readline()
        if not line:
            return None
        parsed = json.loads(line)
        if isinstance(parsed, dict) and parsed.get("method"):
            st = load_state()
            st["calls"].append({"method": parsed["method"], "params": parsed.get("params") or {}})
            save_state(st)
        return parsed

    codex_home = pathlib.Path(os.environ.get("CODEX_HOME", "."))
    sessions_dir = codex_home / "sessions"
    sessions_dir.mkdir(parents=True, exist_ok=True)

    # Record observed environment keys + CLI args for isolation assertions
    state = load_state()
    state["last_env_keys"] = sorted(os.environ.keys())
    state["last_argv"] = sys.argv[1:]
    state["home"] = str(codex_home)
    state["user_home"] = os.environ.get("HOME", "")
    state["has_login"] = (codex_home / "auth.json").is_file()
    state["last_mcp_token"] = os.environ.get("NEXUS_MCP_BEARER_TOKEN", "")
    save_state(state)

    if scenario.get("stderr_secret"):
        sys.stderr.write(f"auth header Bearer {scenario['stderr_secret']} sk-secretkey1234567890\\n")
        sys.stderr.flush()

    active_thread = None

    while True:
        msg = read_msg()
        if msg is None:
            break
        method = msg.get("method")
        rid = msg.get("id")
        params = msg.get("params") or {}

        state = load_state()

        if method and method == scenario.get("exit_at"):
            print("Error loading config: private-endpoint-value", file=sys.stderr, flush=True)
            if scenario.get("hold_open"):
                os.close(1)
                time.sleep(8)
            sys.exit(17)

        if method == "initialize":
            if scenario.get("fail_initialize"):
                send({"id": rid, "error": {"code": -32603, "message": "init failed"}})
                continue
            send({
                "id": rid,
                "result": {
                    "codexHome": str(codex_home),
                    "platformFamily": "unix",
                    "platformOs": "linux",
                    "userAgent": version_str,
                },
            })
            continue

        if method == "initialized":
            continue

        if state.get("overload_remaining", 0) > 0 and method in ("thread/start", "turn/start"):
            state["overload_remaining"] -= 1
            save_state(state)
            send({"id": rid, "error": {"code": -32001, "message": "server overloaded"}})
            continue

        policy = {}
        if params.get("approvalPolicy") == "never" and not scenario.get("ignore_policy"):
            policy = {"sandbox": {"type": "readOnly"}, "approvalPolicy": params.get("approvalPolicy")}
        if method in ("thread/start", "thread/resume", "thread/fork"):
            if 'default_permissions="nexus"' in sys.argv:
                policy["activePermissionProfile"] = {"id": "nexus"}
            state = load_state()
            state["last_thread_params"] = {"method": method, "params": params}
            save_state(state)
        if method == "thread/start":
            if scenario.get("auth_error"):
                send({"id": rid, "error": {"code": -32000, "message": "401 Unauthorized: invalid_api_key"}})
                continue
            tid = f"thr_{state['next_thread_num']}"
            state["next_thread_num"] += 1
            save_state(state)
            (sessions_dir / f"{tid}.json").write_text(json.dumps({"id": tid, "turns": []}), "utf-8")
            active_thread = tid
            send({"id": rid, "result": {**policy, "thread": {"id": tid}}})
            continue

        if method == "thread/resume":
            wanted = params.get("threadId", "")
            rollout = sessions_dir / f"{wanted}.json"
            if scenario.get("resume_error"):
                send({"id": rid, "error": {"code": -32600, "message": scenario["resume_error"]}})
                continue
            if scenario.get("wrong_id"):
                send({"id": rid, "result": {"thread": {"id": "unexpected"}}})
                continue
            if scenario.get("fail_resume") or not rollout.exists():
                send({"id": rid, "error": {"code": -32602, "message": f"thread {wanted} not found"}})
                continue
            if scenario.get("baseline"):
                send({"method": "thread/tokenUsage/updated", "params": {
                    "threadId": wanted, "turnId": "previous", "tokenUsage": {
                        "total": {"totalTokens": scenario["baseline"]}}}})
            active_thread = wanted
            send({"id": rid, "result": {**policy, "thread": {"id": wanted}}})
            continue

        if method == "thread/fork":
            parent_tid = params.get("threadId", "")
            rollout = sessions_dir / f"{parent_tid}.json"
            if not rollout.exists():
                send({"id": rid, "error": {"code": -32602, "message": f"parent {parent_tid} missing"}})
                continue
            new_tid = f"thr_fork_{state['next_thread_num']}"
            state["next_thread_num"] += 1
            save_state(state)
            (sessions_dir / f"{new_tid}.json").write_text(rollout.read_text("utf-8"), "utf-8")
            active_thread = new_tid
            send({"id": rid, "result": {**policy, "thread": {"id": new_tid}}})
            continue

        if method == "turn/interrupt":
            send({"id": rid, "result": {}})
            send({
                "method": "turn/completed",
                "params": {"threadId": params.get("threadId", active_thread), "turn": {"id": params.get("turnId", "turn_1"), "status": "interrupted"}},
            })
            continue

        if method == "turn/start":
            tid = params.get("threadId") or active_thread or "thr_1"
            turn_id = "turn_1"
            send({"id": rid, "result": {"turn": {"id": turn_id}}})
            send({"method": "turn/started", "params": {"threadId": tid, "turn": {"id": turn_id}}})

            mode = scenario.get("mode", "basic")
            if mode == "steer":
                correction = read_msg()
                assert correction["method"] == "turn/steer"
                assert correction["params"] == {"expectedTurnId": turn_id, "threadId": tid,
                    "input": [{"type": "text", "text": "change scope"}]}
                send({"id": correction["id"], "result": {"turnId": scenario["ack"]}})

            if mode == "metered":
                for last, total in scenario["usage"]:
                    send({"method": "thread/tokenUsage/updated", "params": {
                        "threadId": tid, "turnId": turn_id, "tokenUsage": {
                            "last": {"totalTokens": last}, "total": {"totalTokens": total}}}})
                send({"method": "turn/completed", "params": {
                    "threadId": tid, "turn": {"id": turn_id, "status": "completed"}}})
                continue

            if mode == "crash_mid_turn":
                send({"method": "item/agentMessage/delta", "params": {"threadId": tid, "turnId": turn_id, "delta": "partial..."}})
                sys.exit(1)

            if mode == "wait_for_interrupt":
                state["waiting_for_interrupt"] = True
                save_state(state)
                # Stay alive reading stdin until turn/interrupt arrives
                while True:
                    sub = read_msg()
                    if sub is None:
                        sys.exit(0)
                    if sub.get("method") == "turn/interrupt":
                        send({"id": sub["id"], "result": {}})
                        send({"method": "turn/completed", "params": {"threadId": tid, "turn": {"id": turn_id, "status": "interrupted"}}})
                        break
                continue

            if mode == "slow_timeout":
                time.sleep(2.5)
                continue

            if mode == "permissions_escalation":
                send({
                    "id": 901,
                    "method": "item/permissions/requestApproval",
                    "params": {"threadId": tid, "turnId": turn_id, "itemId": "perm_1", "permissions": {"network": {"enabled": True}}},
                })
                perm_reply = read_msg()
                state = load_state()
                state["last_permissions_reply"] = perm_reply
                save_state(state)

            if mode in ("approval_command", "approval_patch"):
                cmd_text = scenario.get("command", "pytest -q")
                item_id = "item_cmd_1"
                if mode == "approval_patch":
                    send({
                        "method": "item/started",
                        "params": {
                            "threadId": tid,
                            "turnId": turn_id,
                            "item": {
                                "id": item_id,
                                "type": "fileChange",
                                "changes": [{"kind": {"type": "update"}, "path": "app.py"}],
                            },
                        },
                    })
                    send({
                        "id": 700,
                        "method": "item/fileChange/requestApproval",
                        "params": {"threadId": tid, "turnId": turn_id, "itemId": item_id, "startedAtMs": 1000, "reason": "Apply patch"},
                    })
                else:
                    send({
                        "method": "item/started",
                        "params": {
                            "threadId": tid,
                            "turnId": turn_id,
                            "item": {"id": item_id, "type": "commandExecution", "command": cmd_text, "cwd": os.getcwd()},
                        },
                    })
                    send({
                        "id": 701,
                        "method": "item/commandExecution/requestApproval",
                        "params": {
                            "threadId": tid,
                            "turnId": turn_id,
                            "itemId": item_id,
                            "startedAtMs": 1000,
                            "command": cmd_text,
                            "cwd": os.getcwd(),
                        },
                    })
                reply = read_msg()
                if reply is None:
                    break
                if reply.get("method") == "turn/interrupt":
                    send({"id": reply["id"], "result": {}})
                    send({"method": "turn/completed", "params": {"threadId": tid, "turn": {"id": turn_id, "status": "interrupted"}}})
                    continue
                decision = (reply.get("result") or {}).get("decision", "decline")
                state = load_state()
                state.setdefault("approval_decisions", []).append(decision)
                save_state(state)
                if decision in ("accept", "acceptForSession"):
                    item_done = (
                        {"id": item_id, "type": "fileChange", "status": "completed", "changes": [{"kind": {"type": "update"}, "path": "app.py"}]}
                        if mode == "approval_patch"
                        else {"id": item_id, "type": "commandExecution", "command": cmd_text, "cwd": os.getcwd(), "exitCode": 0, "aggregatedOutput": "1 passed\\n"}
                    )
                    reply_text = "Approved action completed."
                else:
                    item_done = (
                        {"id": item_id, "type": "fileChange", "status": "declined", "changes": [{"kind": {"type": "update"}, "path": "app.py"}]}
                        if mode == "approval_patch"
                        else {"id": item_id, "type": "commandExecution", "command": cmd_text, "cwd": os.getcwd(), "status": "declined"}
                    )
                    reply_text = "Action was declined; stopping safely."
                send({"method": "item/completed", "params": {"threadId": tid, "turnId": turn_id, "item": item_done}})
                send({"method": "item/completed", "params": {"threadId": tid, "turnId": turn_id, "item": {"id": "msg_1", "type": "agentMessage", "text": reply_text}}})
                send({
                    "method": "thread/tokenUsage/updated",
                    "params": {
                        "threadId": tid,
                        "turnId": turn_id,
                        "tokenUsage": {"last": {"inputTokens": 120, "cachedInputTokens": 40, "outputTokens": 30, "reasoningOutputTokens": 10, "totalTokens": 150}},
                    },
                })
                send({"method": "turn/completed", "params": {"threadId": tid, "turn": {"id": turn_id, "status": "completed"}}})
                continue

            # Default rich turn: reasoning + tool + mcp tool + artifact + answer + usage
            send({"method": "item/reasoning/summaryTextDelta", "params": {"threadId": tid, "turnId": turn_id, "delta": "Checking workspace..."}})
            send({"method": "item/completed", "params": {"threadId": tid, "turnId": turn_id, "item": {"id": "rsn_1", "type": "reasoning", "summary": ["Checking workspace..."]}}})

            if scenario.get("interim_answer"):
                interim = scenario["interim_answer"]
                send({"method": "item/agentMessage/delta", "params": {"threadId": tid, "turnId": turn_id, "delta": interim}})
                send({"method": "item/completed", "params": {"threadId": tid, "turnId": turn_id, "item": {"id": "msg_interim", "type": "agentMessage", "text": interim}}})

            if scenario.get("emit_tools", True):
                send({
                    "method": "item/started",
                    "params": {"threadId": tid, "turnId": turn_id, "item": {"id": "cmd_1", "type": "commandExecution", "command": "ls -la", "cwd": os.getcwd()}},
                })
                send({"method": "item/commandExecution/outputDelta", "params": {"threadId": tid, "turnId": turn_id, "itemId": "cmd_1", "delta": "total 0\\n"}})
                send({
                    "method": "item/completed",
                    "params": {
                        "threadId": tid,
                        "turnId": turn_id,
                        "item": {"id": "cmd_1", "type": "commandExecution", "command": "ls -la", "cwd": os.getcwd(), "exitCode": 0, "aggregatedOutput": "total 0\\n"},
                    },
                })
                send({
                    "method": "item/started",
                    "params": {
                        "threadId": tid,
                        "turnId": turn_id,
                        "item": {"id": "mcp_1", "type": "mcpToolCall", "server": "nexus_platform", "tool": "search_knowledge", "arguments": {"query": "architecture"}},
                    },
                })
                send({
                    "method": "item/completed",
                    "params": {
                        "threadId": tid,
                        "turnId": turn_id,
                        "item": {"id": "mcp_1", "type": "mcpToolCall", "server": "nexus_platform", "tool": "search_knowledge", "arguments": {"query": "architecture"}, "result": "Found [ID:1]"},
                    },
                })

            for method in scenario.get("compaction", []):
                send({"method": method, "params": {"threadId": tid, "turnId": turn_id,
                    "item": {"id": "compress-1", "type": "contextCompaction"}}})

            if scenario.get("write_output_file"):
                roots = next(arg.split("=", 1)[1] for arg in sys.argv if arg.startswith("sandbox_workspace_write.writable_roots="))
                out_dir = pathlib.Path(json.loads(roots)[0])
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / scenario["write_output_file"]).write_text("generated by codex", "utf-8")

            answer = scenario.get("answer", "Codex task finished.")
            for chunk in (answer[:6], answer[6:]):
                if chunk:
                    send({"method": "item/agentMessage/delta", "params": {"threadId": tid, "turnId": turn_id, "delta": chunk}})
            send({"method": "item/completed", "params": {"threadId": tid, "turnId": turn_id, "item": {"id": "msg_final", "type": "agentMessage", "text": answer}}})
            send({
                "method": "thread/tokenUsage/updated",
                "params": {
                    "threadId": tid,
                    "turnId": turn_id,
                    "tokenUsage": {"last": {"inputTokens": 200, "cachedInputTokens": 50, "outputTokens": 40, "reasoningOutputTokens": 12, "totalTokens": 240}},
                },
            })
            send({"method": "turn/completed", "params": {"threadId": tid, "turn": {"id": turn_id, "status": "completed"}}})
    '''
)


class StaticCredentialResolver:
    def __init__(self, secret: str = "sk-test-codex-secret-999999") -> None:
        self.secret = secret

    def resolve(self, reference, *, principal_id, run_id):
        return CredentialLease(self.secret, utc_now() + timedelta(minutes=5))


@pytest.fixture
def fake_codex_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ws_dir = tmp_path / "workspaces"
    ws_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("nexus_worker.sandbox_runtime.workspace_root", lambda: ws_dir)
    monkeypatch.setattr("nexus_worker.codex.workspace_root", lambda: ws_dir)

    script_path = tmp_path / "fake_codex.py"
    script_path.write_text(FAKE_CODEX_SCRIPT, encoding="utf-8")
    script_path.chmod(script_path.stat().st_mode | stat.S_IEXEC)

    # Wrap with current python interpreter so virtualenv works cleanly
    wrapper_path = tmp_path / "fake-codex"
    scenario_file = tmp_path / "scenario.json"
    state_file = tmp_path / "state.json"
    scenario_file.write_text("{}", encoding="utf-8")
    state_file.write_text(json.dumps({"calls": [], "overload_remaining": 0, "next_thread_num": 1}), encoding="utf-8")
    wrapper_path.write_text(
        f"#!/bin/sh\n"
        f"export FAKE_CODEX_SCENARIO_FILE={json.dumps(str(scenario_file))}\n"
        f"export FAKE_CODEX_STATE_FILE={json.dumps(str(state_file))}\n"
        f"exec {json.dumps(sys.executable)} {json.dumps(str(script_path))} \"$@\"\n",
        encoding="utf-8",
    )
    wrapper_path.chmod(wrapper_path.stat().st_mode | stat.S_IEXEC)

    def set_scenario(**kwargs) -> None:
        scenario_file.write_text(json.dumps(kwargs), encoding="utf-8")

    def read_state() -> dict:
        return json.loads(state_file.read_text("utf-8"))

    def set_overload(count: int) -> None:
        cur = read_state()
        cur["overload_remaining"] = count
        state_file.write_text(json.dumps(cur), encoding="utf-8")

    return wrapper_path, set_scenario, read_state, set_overload


def _create_codex_stack(
    factory,
    *,
    tools: tuple[str, ...] = (),
    budgets: dict | None = None,
    principal_id: str = "codex-owner",
    protocol: str = "openai_responses",
    base_url: str = "https://api.example.invalid/v1",
    mode: str = "custom",
):
    principal = Principal(principal_id, "test")
    with factory() as db:
        tenant = create_tenant(db, principal, "CodexSpace")
        with db.begin():
            for name in tools:
                register_resource(db, tenant_id=tenant.id, kind="tool", resource_id=name, version_id="v1")
        cred = create_credential_reference(
            db, principal, tenant.id, backend="environment", handle="env://OPENAI_API_KEY"
        )
        model = create_model_profile(
            db,
            principal,
            tenant.id,
            name="gpt-codex",
            provider="openai",
            model_name="gpt-5-codex",
            credential_reference_id=cred.id,
            options={"protocol": protocol, "base_url": base_url},
        )
        effective_budgets = dict(budgets or {"max_tokens": 100000})
        effective_budgets["codex"] = {**effective_budgets.get("codex", {}), "mode": mode}
        agent = create_agent(
            db,
            principal,
            tenant.id,
            name="Codex Engineer",
            description="External Codex runtime agent",
            runtime_type="codex",
            instructions="Write clean code inside the workspace." if mode == "custom" else "",
            model_profile_id=model.id,
            budgets=effective_budgets,
            bindings=[
                {
                    "kind": "tool",
                    "resource_id": name,
                    "resource_version_id": "v1",
                    "source_tenant_id": str(tenant.id),
                    "config": {},
                }
                for name in tools
            ],
        )
        session = create_session(db, principal, tenant.id, agent_id=agent.id)
    return principal, tenant, model, agent, session


def _claim_and_run_async(factory, settings: CodexSettings, *, resolver=None, model_factory=None):
    while True:
        with factory() as db:
            task_id = claim_next(db, "codex-worker")
            assert task_id is not None
            msg_type = db.get(OutboxRecord, task_id).message_type
        if msg_type == "run.execute":
            break
        with factory() as db, db.begin():
            db.get(OutboxRecord, task_id).completed_at = utc_now()
    return execute_native(
        factory,
        task_id,
        "codex-worker",
        resolver=resolver or StaticCredentialResolver(),
        model_factory=model_factory,
        codex_settings_override=settings,
    )


def test_probe_version_gate_and_clean_env_scrubbing(fake_codex_env, monkeypatch):
    codex_bin, set_scenario, read_state, _ = fake_codex_env

    # Supported version + initialize handshake
    probe_ok = asyncio.run(probe_codex_runtime(str(codex_bin)))
    assert probe_ok.available is True
    assert probe_ok.version == (0, 167, 2)
    assert probe_ok.version_supported is True
    assert probe_ok.handshake_verified is True
    matrix = probe_ok.capabilities(mcp_bridge_configured=True)
    assert matrix.supports("text_stream") is True
    assert matrix.supports("approvals") is True
    assert matrix.status_of("network_control") == "unverified"
    assert matrix.supports("network_control") is False
    # Capability declarations come from deployment config, not the detected version.
    assert matrix.supports("steer") is False
    assert probe_ok.capabilities(steer_verified=True).supports("steer") is True

    # The version floor alone must never imply that initialize succeeded or that steer is declared.
    set_scenario(version="codex-cli 0.125.0")
    older = asyncio.run(probe_codex_runtime(str(codex_bin)))
    assert older.version_supported
    assert not older.capabilities().supports("steer")
    assert asyncio.run(probe_codex_runtime(str(codex_bin))).handshake_verified
    set_scenario(version="codex-cli 0.125.0", fail_initialize=True)
    failed = asyncio.run(probe_codex_runtime(str(codex_bin)))
    assert failed.reason == "initialize_failed"
    assert not failed.handshake_verified
    assert not failed.capabilities().supports("text_stream")

    # Below 0.125.0 minimum -> unsupported
    set_scenario(version="codex-cli 0.124.9")
    probe_old = probe_codex_cli_sync(str(codex_bin))
    assert probe_old.available is True
    assert probe_old.version_supported is False
    assert probe_old.reason == "version_below_minimum"
    assert probe_old.capabilities().supports("text_stream") is False

    # Missing binary -> binary_not_found
    probe_missing = probe_codex_cli_sync("/nonexistent/codex-binary-xyz")
    assert probe_missing.available is False
    assert probe_missing.reason == "binary_not_found"

    # Secret scrubbing in environment & stderr redaction
    clean = build_clean_env(
        codex_home="/tmp/ch",
        extra_env={"NEXUS_CODEX_API_KEY": "sk-123"},
        base_env={
            "PATH": "/usr/bin",
            "DATABASE_URL": "postgresql://secret:pw@db/prod",
            "NEXUS_MASTER_KEY": "top-secret",
        },
    )
    assert "DATABASE_URL" not in clean
    assert "NEXUS_MASTER_KEY" not in clean
    assert clean["CODEX_HOME"] == "/tmp/ch"
    redacted = redact_diagnostic_text(
        "Failed: Bearer nxr_abcdef1234567890 key=sk-secretvalue123456 custom_val",
        extra_secrets=("custom_val",),
    )
    assert "nxr_abcdef" not in redacted
    assert "sk-secretvalue" not in redacted
    assert "custom_val" not in redacted

    # Windows npm `codex.cmd` shim resolution directly finds vendor `codex.exe`
    from nexus_runtimes.adapters.codex.client import _resolve_windows_npm_shim

    npm_dir = codex_bin.parent / "win_npm"
    js_entry = npm_dir / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
    win_exe = (
        npm_dir
        / "node_modules"
        / "@openai"
        / "codex-win32-x64"
        / "vendor"
        / "x86_64-pc-windows-msvc"
        / "bin"
        / "codex.exe"
    )
    js_entry.parent.mkdir(parents=True, exist_ok=True)
    win_exe.parent.mkdir(parents=True, exist_ok=True)
    js_entry.write_text("// stub", encoding="utf-8")
    win_exe.write_text("MZ", encoding="utf-8")
    shim = npm_dir / "codex.cmd"
    shim.write_text('@ECHO off\r\nnode "%~dp0\\node_modules\\@openai\\codex\\bin\\codex.js" %*\r\n', encoding="utf-8")
    assert _resolve_windows_npm_shim(shim) == [str(win_exe)]
    nested = js_entry.parents[1] / win_exe.relative_to(npm_dir)
    nested.parent.mkdir(parents=True)
    win_exe.rename(nested)
    assert _resolve_windows_npm_shim(shim) == [str(nested)]


def test_agent_validation_blocks_unsupported_tools_and_unverified_skill_capabilities(database):  # noqa: F811
    principal = Principal("validator-owner", "test")
    with database() as db:
        tenant = create_tenant(db, principal, "ValidationSpace")
        with db.begin():
            for name in ("todo", "load_skill", "read_skill_file", "search_knowledge"):
                register_resource(db, tenant_id=tenant.id, kind="tool", resource_id=name, version_id="v1")
            skill_id, ver_id = new_id(), new_id()
            creator_id = resolve_user(db, principal).id
            now = utc_now()
            db.add(
                SkillRecord(
                    id=skill_id,
                    tenant_id=tenant.id,
                    name="net-skill",
                    source="admin",
                    current_version_id=ver_id,
                    created_by=creator_id,
                    created_at=now,
                )
            )
            db.add(
                SkillVersionRecord(
                    id=ver_id,
                    skill_id=skill_id,
                    tenant_id=tenant.id,
                    version=1,
                    description="Needs network control",
                    skill_md="---\nname: net-skill\n---\nBody",
                    body="Body",
                    tools=[],
                    execution="sandbox",
                    extra={"required_capabilities": ["network_control"]},
                    content_hash="abc123",
                    created_by=creator_id,
                    created_at=now,
                )
            )
            register_resource(
                db, tenant_id=tenant.id, kind="skill", resource_id="net-skill", version_id=str(ver_id)
            )
        model = create_model_profile(
            db, principal, tenant.id, name="m", provider="openai", model_name="gpt-5", options={}
        )
        tenant_id, model_id = tenant.id, model.id

    from nexus_platform.skills.service import list_skills

    with database() as db:
        skill = next(row for row in list_skills(db, principal, tenant_id) if row["name"] == "net-skill")
        assert skill["codex_unsupported_capability"] == "network_control"

    # Native-only stateful tool `todo` is rejected for Codex
    with database() as db, pytest.raises(InvalidConfiguration, match="codex_unsupported_tool:todo"):
        create_agent(
            db,
            principal,
            tenant_id,
            name="BadToolCodex",
            description="",
            runtime_type="codex",
            instructions="prompt",
            model_profile_id=model_id,
            budgets={"codex": {"mode": "custom"}},
            bindings=[
                {"kind": "tool", "resource_id": "todo", "resource_version_id": "v1", "source_tenant_id": str(tenant_id), "config": {}}
            ],
        )

    # Skill requiring unverified `network_control` is rejected for Codex
    with database() as db, pytest.raises(InvalidConfiguration, match="runtime_capability_unavailable:network_control"):
        create_agent(
            db,
            principal,
            tenant_id,
            name="BadSkillCodex",
            description="",
            runtime_type="codex",
            instructions="prompt",
            model_profile_id=model_id,
            budgets={"codex": {"mode": "custom"}},
            bindings=[
                {"kind": "tool", "resource_id": "load_skill", "resource_version_id": "v1", "source_tenant_id": str(tenant_id), "config": {}},
                {"kind": "tool", "resource_id": "read_skill_file", "resource_version_id": "v1", "source_tenant_id": str(tenant_id), "config": {}},
                {"kind": "skill", "resource_id": "net-skill", "resource_version_id": str(ver_id), "source_tenant_id": str(tenant_id), "config": {}},
            ],
        )


def test_codex_full_turn_projection_overload_retry_resume_fork_and_artifacts(
    database, fake_codex_env, monkeypatch  # noqa: F811
):
    monkeypatch.setenv("DATABASE_URL", "postgresql://should-not-leak:secret@localhost/prod")
    codex_bin, set_scenario, read_state, set_overload = fake_codex_env
    set_scenario(answer="Architecture verified [ID:1].", write_output_file="report.md")
    set_overload(2)  # Verify -32001 exponential backoff recovery

    principal, tenant, _, _, session = _create_codex_stack(database, tools=("search_knowledge", "load_skill"))
    settings = CodexSettings(
        enabled=True,
        codex_bin=str(codex_bin),
        auth_mode="model_profile",
    )

    with database() as db:
        run1, _ = create_run(db, principal, tenant.id, session.id, message="Inspect repo", idempotency_key="c-run-1")
        run1_id = run1.id

    asyncio.run(_claim_and_run_async(database, settings))

    state_after_1 = read_state()
    assert 'sandbox_mode="workspace-write"' in state_after_1["last_argv"]
    assert "DATABASE_URL" not in state_after_1["last_env_keys"]
    assert 'model_provider="nexus_provider"' in state_after_1["last_argv"]
    assert "NEXUS_CODEX_API_KEY" in state_after_1["last_env_keys"]
    assert "OPENAI_API_KEY" not in state_after_1["last_env_keys"]
    assert any(c["method"] == "thread/start" for c in state_after_1["calls"])

    with database() as db:
        r1 = db.get(RunRecord, run1_id)
        assert r1.status == "completed"
        binding = db.scalar(
            select(RuntimeSessionBindingRecord).where(RuntimeSessionBindingRecord.session_id == session.id)
        )
        assert binding is not None and binding.external_session_id == "thr_1"

        invocations = list(
            db.scalars(select(ToolInvocationRecord).where(ToolInvocationRecord.run_id == run1_id))
        )
        assert {inv.input_summary["tool_name"] for inv in invocations} == {"exec_command", "search_knowledge"}
        assert all(inv.status == "completed" for inv in invocations)

        msgs = list(
            db.scalars(
                select(MessageRecord).where(MessageRecord.session_id == session.id).order_by(MessageRecord.sequence)
            )
        )
        assert msgs[-1].role == "assistant"
        assert msgs[-1].content == "Architecture verified [ID:1]."
        last_msg_id = msgs[-1].id

        traj = db.scalar(select(RunTrajectoryRecord).where(RunTrajectoryRecord.run_id == run1_id))
        assert traj is not None and traj.status == "completed"
        assert traj.response_snapshot["text"] == msgs[-1].content
        assert traj.response_snapshot["tool_calls"]
        assert {tool["name"] for tool in traj.request_snapshot["tools"]} == {
            "toolbox",
        }
        # inputTokens=200 (includes 50 cached) + outputTokens=40 -> total 240, uncached 150
        assert traj.usage["total_tokens"] == 240
        assert traj.usage["cached_tokens"] == 50
        assert traj.response_snapshot["context_input_tokens"] == 200
        assert traj.usage["uncached_input_tokens"] == 150

        artifact = db.scalar(select(ArtifactRecord).where(ArtifactRecord.run_id == run1_id))
        assert artifact is not None and artifact.name == "report.md"

    with database() as db:
        persisted_events = list_events(db, principal, tenant.id, run1_id, 0)
        events = [e.event_type for e in persisted_events]
        assert "reasoning.completed" in events
        assert "tool.started" in events and "tool.completed" in events
        assert "usage.updated" in events and "run.completed" in events
        reasoning_ev = next(e for e in persisted_events if e.event_type == "reasoning.completed")
        assert reasoning_ev.payload["text"] == "Checking workspace..."
        message_events = [e for e in persisted_events if e.event_type == "message.completed"]
        assert [(e.payload["text"], bool(e.payload.get("interim"))) for e in message_events] == [
            ("Architecture verified [ID:1].", False),
        ]
        assert message_events[0].payload["turn"] > reasoning_ev.payload["turn"]

    # Turn 2 on the same session -> issues thread/resume for thr_1
    set_scenario(answer="Second turn reply.", emit_tools=False)
    with database() as db:
        run2, _ = create_run(db, principal, tenant.id, session.id, message="Follow up", idempotency_key="c-run-2")
        run2_id = run2.id
        msgs_now = list(
            db.scalars(
                select(MessageRecord).where(MessageRecord.session_id == session.id).order_by(MessageRecord.sequence)
            )
        )
    asyncio.run(_claim_and_run_async(database, settings))
    calls_2 = read_state()["calls"]
    assert any(c["method"] == "thread/resume" and c["params"].get("threadId") == "thr_1" for c in calls_2)
    with database() as db:
        assert db.get(RunRecord, run2_id).status == "completed"
        tail_msg = db.scalars(
            select(MessageRecord).where(MessageRecord.session_id == session.id).order_by(MessageRecord.sequence.desc())
        ).first()

    # Full-tail session fork -> issues thread/fork from thr_1
    with database() as db:
        fork_info = fork_at_message(db, principal, tenant.id, session.id, tail_msg.id)
        branch_session_id = UUID(fork_info["id"])
        run_fork, _ = create_run(
            db, principal, tenant.id, branch_session_id, message="Branched turn", idempotency_key="c-run-fork"
        )
        run_fork_id = run_fork.id
    asyncio.run(_claim_and_run_async(database, settings))
    calls_fork = read_state()["calls"]
    assert any(c["method"] == "thread/fork" and c["params"].get("threadId") == "thr_1" for c in calls_fork)
    with database() as db:
        assert db.get(RunRecord, run_fork_id).status == "completed"
        fork_binding = db.scalar(
            select(RuntimeSessionBindingRecord).where(RuntimeSessionBindingRecord.session_id == branch_session_id)
        )
        assert fork_binding is not None and fork_binding.external_session_id.startswith("thr_fork_")

    # Rewind text-only turn on branch -> clears binding so next run starts fresh thread with seed
    with database() as db:
        branch_last = db.scalars(
            select(MessageRecord).where(MessageRecord.session_id == branch_session_id).order_by(MessageRecord.sequence.desc())
        ).first()
        branch_user = db.scalars(
            select(MessageRecord)
            .where(MessageRecord.session_id == branch_session_id, MessageRecord.role == "user")
            .order_by(MessageRecord.sequence.desc())
        ).first()
        branch_user_id = branch_user.id
    with database() as db:
        rewind_to_message(db, principal, tenant.id, branch_session_id, branch_user_id)
    with database() as db:
        assert (
            db.scalar(
                select(RuntimeSessionBindingRecord).where(RuntimeSessionBindingRecord.session_id == branch_session_id)
            )
            is None
        )
        _ = last_msg_id, msgs_now, branch_last


def test_custom_mode_prompt_and_original_cli_defaults(database, fake_codex_env):
    """自定义模式只写平台基础指令并保留项目指令；原生模式不覆盖 CLI 默认。"""
    binary, scenario, state, _ = fake_codex_env
    settings = CodexSettings(enabled=True, codex_bin=str(binary), auth_mode="model_profile", network_access=False)
    scenario(emit_tools=False, answer="ok")

    principal, tenant, _, _, session = _create_codex_stack(
        database, tools=("load_skill",), mode="custom",
        budgets={"max_tokens": 100000},
    )
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="任务", idempotency_key="custom-mode")
        principal_id = run.principal_id
    asyncio.run(_claim_and_run_async(database, settings))
    custom = state()
    thread = custom["last_thread_params"]["params"]
    assert "Write clean code inside the workspace." in thread["baseInstructions"]
    assert "Shell:" not in thread["baseInstructions"] and "## Tools" not in thread["baseInstructions"]
    assert "Use Nexus MCP" in thread["baseInstructions"]
    assert "personality" not in thread
    assert Path(thread["cwd"]).name == "workspace"
    assert "Personal workspace root is current working directory (`.`)" in thread["baseInstructions"]
    assert "../runtime/sessions/" in thread["baseInstructions"]
    assert f"{session.id}/outputs" in thread["baseInstructions"]
    assert "session workspace" not in thread["baseInstructions"]
    assert "developerInstructions" not in thread
    assert "sandbox_workspace_write.network_access=false" in custom["last_argv"]
    assert "skills.bundled.enabled=false" not in custom["last_argv"]
    assert "project_doc_max_bytes=0" not in custom["last_argv"]
    assert "include_permissions_instructions=false" not in custom["last_argv"]
    assert any("mcp_servers.nexus.url" in arg for arg in custom["last_argv"])
    home = Path(custom["home"])
    assert home.parts[-4] == "users" and home.parent.name == "runtime" and home.name == ".codex"
    assert home.parent.name and home.parts[-6] == "tenants"
    assert Path(custom["user_home"]) == home.parent / "home"
    assert not (Path(thread["cwd"]) / "home").exists()

    # 客户定制保留当前用户的全局指令，指令变更后重建线程。
    (home / "AGENTS.md").write_text("global rules", encoding="utf-8")
    with database() as db:
        blocked, _ = create_run(db, principal, tenant.id, session.id, message="blocked", idempotency_key="agents")
    asyncio.run(_claim_and_run_async(database, settings))
    with database() as db:
        assert db.get(RunRecord, blocked.id).status == "completed"
        assert state()["last_thread_params"]["method"] == "thread/start"
    (home / "AGENTS.md").unlink()

    # 默认模式不覆盖 baseInstructions 与 developerInstructions，保持官方原生 Tool/Skill 机制并按授权接入 MCP。
    scenario(emit_tools=False, answer="native-ok")
    original_principal, original_tenant, _, _, original_session = _create_codex_stack(
        database, principal_id="codex-original", mode="original", tools=("load_skill", "manage_skill", "save_skill"))
    with database() as db:
        original_run, _ = create_run(
            db, original_principal, original_tenant.id, original_session.id,
            message="plain", idempotency_key="original-mode")
    asyncio.run(_claim_and_run_async(database, settings))
    original = state()
    original_thread = original["last_thread_params"]["params"]
    assert "baseInstructions" not in original_thread and "developerInstructions" not in original_thread
    assert "project_doc_max_bytes=0" not in original["last_argv"]
    assert any("mcp_servers.nexus" in arg for arg in original["last_argv"])
    # 用户级 .codex/skills 在非只读模式下对官方原生 Skill 可写，且严格限定在用户隔离目录内。
    orig_skills = str(Path(original["home"]) / "skills")
    assert any(orig_skills in arg and "writable_roots" in arg for arg in original["last_argv"])
    assert any(f'"{orig_skills}"="write"' in arg for arg in original["last_argv"])
    with database() as db:
        assert db.get(RunRecord, original_run.id).status == "completed"


def test_codex_inflight_approval_session_grant_immediate_revocation_and_guard(
    database, fake_codex_env  # noqa: F811
):
    install_channels(database, RunEventSettings(backend="memory"))
    codex_bin, set_scenario, read_state, _ = fake_codex_env
    principal, tenant, _, _, session = _create_codex_stack(database)
    settings = CodexSettings(enabled=True, codex_bin=str(codex_bin), auth_mode="model_profile")

    # 1. Policy approval -> approve with remember='session' -> worker wakes in-flight & sends single 'accept'
    set_scenario(mode="approval_command", command="pytest tests/")
    with database() as db:
        run1, _ = create_run(db, principal, tenant.id, session.id, message="Run tests", idempotency_key="ap-1")
        run1_id = run1.id

    async def _approve_in_flight():
        worker_task = asyncio.create_task(_claim_and_run_async(database, settings))
        # Wait for Run to enter waiting_approval while holding its lease
        pending = []
        for _ in range(80):
            with database() as db:
                row = db.get(RunRecord, run1_id)
                status, owner = row.status, row.lease_owner
            if status == "waiting_approval":
                assert owner == "codex-worker"
                with database() as db:
                    pending = approvals.list_pending(db, principal, tenant.id, run1_id)
                break
            await asyncio.sleep(0.05)
        assert len(pending) == 1
        assert pending[0]["tool_name"] == "exec_command"
        assert pending[0]["rememberable"] is True

        with database() as db:
            res = approvals.resolve(
                db, principal, tenant.id, run1_id, UUID(pending[0]["id"]), True, remember="session"
            )
            assert res["status"] == "approved"
        with database() as db:
            # Outbox delivery must NOT be re-queued while leased in-flight
            task = db.scalar(select(OutboxRecord).where(OutboxRecord.run_id == run1_id))
            assert task.lease_owner == "codex-worker"

        await asyncio.wait_for(worker_task, timeout=10.0)

    asyncio.run(_approve_in_flight())
    with database() as db:
        assert db.get(RunRecord, run1_id).status == "completed"
    # Adapter MUST send "accept" (never "acceptForSession") so Nexus retains revocation control
    assert read_state()["approval_decisions"][-1] == "accept"

    # 2. Second Run in the same session -> auto-approved by session grant without pausing!
    with database() as db:
        run2, _ = create_run(db, principal, tenant.id, session.id, message="Run tests again", idempotency_key="ap-2")
        run2_id = run2.id
    asyncio.run(asyncio.wait_for(_claim_and_run_async(database, settings), timeout=10.0))
    with database() as db:
        assert db.get(RunRecord, run2_id).status == "completed"
        assert db.scalar(select(AuditRecord).where(AuditRecord.action == "approval.grant_used")) is not None
    with database() as db:
        grants = approvals.list_grants(db, principal, tenant.id, session.id)
        assert len(grants) == 1
    with database() as db:
        approvals.revoke_grant(db, principal, tenant.id, session.id, UUID(grants[0]["id"]))

    # 3. Third Run after revoking grant -> prompts again; rejecting yields declined tool & clean finish
    with database() as db:
        run3, _ = create_run(db, principal, tenant.id, session.id, message="Run tests third", idempotency_key="ap-3")
        run3_id = run3.id

    async def _reject_after_revoke():
        worker_task = asyncio.create_task(_claim_and_run_async(database, settings))
        pending = []
        for _ in range(80):
            with database() as db:
                waiting = db.get(RunRecord, run3_id).status == "waiting_approval"
            if waiting:
                with database() as db:
                    pending = approvals.list_pending(db, principal, tenant.id, run3_id)
                break
            await asyncio.sleep(0.05)
        assert len(pending) == 1
        with database() as db:
            approvals.resolve(db, principal, tenant.id, run3_id, UUID(pending[0]["id"]), False)
        await asyncio.wait_for(worker_task, timeout=10.0)

    asyncio.run(_reject_after_revoke())
    assert read_state()["approval_decisions"][-1] == "decline"
    with database() as db:
        assert db.get(RunRecord, run3_id).status == "completed"
        inv3 = db.scalar(select(ToolInvocationRecord).where(ToolInvocationRecord.run_id == run3_id))
        assert inv3.status == "failed" and inv3.error_code == "tool_approval_rejected"

    # 4. Permissions escalation request is always denied with empty permissions
    set_scenario(mode="permissions_escalation")
    with database() as db:
        run4, _ = create_run(db, principal, tenant.id, session.id, message="Escalate", idempotency_key="ap-4")
        run4_id = run4.id
    asyncio.run(_claim_and_run_async(database, settings))
    assert read_state()["last_permissions_reply"]["result"] == {"permissions": {}}
    with database() as db:
        assert db.get(RunRecord, run4_id).status == "completed"


def test_codex_cancellation_and_unexpected_crash_outcomes(database, fake_codex_env):  # noqa: F811
    install_channels(database, RunEventSettings(backend="memory"))
    codex_bin, set_scenario, read_state, _ = fake_codex_env
    principal, tenant, _, _, session = _create_codex_stack(database)
    settings = CodexSettings(enabled=True, codex_bin=str(codex_bin), auth_mode="model_profile")

    # 1. Active cancellation sends turn/interrupt and settles as `cancelled`
    set_scenario(mode="wait_for_interrupt")
    with database() as db:
        run_cancel, _ = create_run(db, principal, tenant.id, session.id, message="Long work", idempotency_key="can-1")
        run_cancel_id = run_cancel.id

    async def _cancel_active():
        worker_task = asyncio.create_task(_claim_and_run_async(database, settings))
        # Run 进入 running 时子进程可能还未启动，等待模拟端确认已进入 Turn。
        async with asyncio.timeout(10):
            while not read_state().get("waiting_for_interrupt"):
                if worker_task.done():
                    await worker_task
                    pytest.fail("Worker ended before turn/start")
                await asyncio.sleep(0.02)
        with database() as db:
            request_cancel(db, principal, tenant.id, run_cancel_id)
        await asyncio.wait_for(worker_task, timeout=10.0)

    asyncio.run(_cancel_active())
    assert any(c["method"] == "turn/interrupt" for c in read_state()["calls"])
    with database() as db:
        assert db.get(RunRecord, run_cancel_id).status == "cancelled"

    # 2. Unexpected subprocess exit mid-turn -> `interrupted` with `codex_process_exited`, NEVER completed
    set_scenario(mode="crash_mid_turn")
    with database() as db:
        run_crash, _ = create_run(db, principal, tenant.id, session.id, message="Crash me", idempotency_key="crash-1")
        run_crash_id = run_crash.id
    asyncio.run(_claim_and_run_async(database, settings))
    with database() as db:
        crashed = db.get(RunRecord, run_crash_id)
        assert crashed.status == "interrupted"
        assert crashed.error_details == {"reason": "codex_process_exited", "phase": "turn", "exit_code": 1}


def test_run_scoped_mcp_token_authorizes_during_run_and_expires_on_finish(database):  # noqa: F811
    from nexus_platform.mcp.run_tokens import issue_run_mcp_token, resolve_run_mcp_token, revoke_run_mcp_token
    from nexus_platform.persistence.models import NativeRunStateRecord

    principal, tenant, _, _, session = _create_codex_stack(database, tools=("search_knowledge",))
    other_principal, other_tenant, _, _, other_session = _create_codex_stack(
        database, tools=("search_knowledge",), principal_id="bob-other"
    )

    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="MCP check", idempotency_key="mcp-tok-1")
        other_run, _ = create_run(
            db, other_principal, other_tenant.id, other_session.id, message="Other", idempotency_key="mcp-tok-2"
        )
        run_id, other_run_id = run.id, other_run.id

    with database() as db, db.begin():
        r = db.get(RunRecord, run_id)
        r.status = "running"
        r.lease_owner = "worker"
        r.lease_until = utc_now() + timedelta(minutes=1)
        token = issue_run_mcp_token(db, run_id, allowlist=["search_knowledge", "todo"], kb_ids=[])

    assert token.startswith("nxr_")

    # Valid while running for matching run_id; strips non-read-only `todo`
    with database() as db:
        scope = resolve_run_mcp_token(db, run_id, token)
        assert scope is not None
        assert scope.tenant_id == tenant.id
        assert scope.owner_id == r.principal_id
        assert scope.allowlist == frozenset({"search_knowledge"})
        # Cannot use against another Run path
        assert resolve_run_mcp_token(db, other_run_id, token) is None

    # HTTP middleware level check: 401 with bad token or wrong run_id, 401 once Run completes/revokes
    mcp_http = endpoint_app(lambda: database)
    with TestClient(mcp_http, base_url="http://127.0.0.1:8000") as http_client:
        bad = http_client.post(f"/{run_id}", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert bad.status_code == 401
        wrong_path = http_client.post(
            f"/{other_run_id}",
            headers={"Authorization": f"Bearer {token}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert wrong_path.status_code == 401
        ok_resp = http_client.post(
            f"/{run_id}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert ok_resp.status_code == 200
        assert "search_knowledge" in ok_resp.text
        assert "todo" not in ok_resp.text

        # Revoke / complete Run -> token immediately returns 401
        with database() as db, db.begin():
            revoke_run_mcp_token(db, run_id)
            db.get(RunRecord, run_id).status = "completed"

        after = http_client.post(
            f"/{run_id}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert after.status_code == 401
    _ = app, get_database_session, get_principal


def test_read_only_home_isolation_and_policy_confirmation(database, fake_codex_env, tmp_path):
    """即使不发起反向审批，未确认只读的线程也不能进入 Turn。"""
    binary, scenario, state, _ = fake_codex_env
    login = tmp_path / "shared"
    login.mkdir()
    (login / "auth.json").write_text("{}", encoding="utf-8")
    (login / "config.toml").write_text("# not imported", encoding="utf-8")
    settings = CodexSettings(enabled=True, codex_bin=str(binary), auth_mode="codex_home",
                             codex_home=login, network_access=True)
    principal, tenant, _, _, session = _create_codex_stack(
        database, budgets={"behavior": {"tool_access": "read_only"}}, protocol="openai_chat_completions",
    )
    for index, ignored in enumerate((False, False, True)):
        scenario(emit_tools=False, ignore_policy=ignored)
        with database() as db:
            run, _ = create_run(db, principal, tenant.id, session.id, message="inspect",
                                idempotency_key=f"readonly-{index}")
            run_id = run.id
        asyncio.run(_claim_and_run_async(database, settings))
        data = state()
        home = Path(data["home"])
        assert home.parts[-4] == "users" and home.parent.name == "runtime" and home.name == ".codex"
        assert data["has_login"] and (home / "auth.json").is_file()
        assert not (home / "config.toml").exists()
        assert 'sandbox_mode="read-only"' in data["last_argv"]
        assert 'approval_policy="never"' in data["last_argv"]
        assert not any("sandbox_workspace_write" in arg for arg in data["last_argv"])
        assert sum(c["method"] == "turn/start" for c in data["calls"]) == min(2, index + 1)
        with database() as db:
            assert db.get(RunRecord, run_id).status == ("failed" if ignored else "completed")
    assert sorted(p.name for p in login.iterdir()) == ["auth.json", "config.toml"]


def test_user_home_is_shared_and_rollouts_are_reclaimed(tmp_path):
    """同一用户的线程共用一个目录；删除会话只删绑定线程，不删除他人或其他线程。"""
    from nexus_platform.sessions.codex_bindings import (
        remove_session_codex_rollouts, remove_user_codex_home, user_codex_home,
    )

    tenant, principal, other = new_id(), new_id(), new_id()
    home = user_codex_home(tmp_path, tenant, principal)
    assert home != user_codex_home(tmp_path, tenant, other)
    assert home != user_codex_home(tmp_path, new_id(), principal)
    assert home.parts[-5:] == (str(tenant), "users", str(principal), "runtime", ".codex")
    folder = home / "sessions/2026/12"
    folder.mkdir(parents=True)
    selected = folder / "rollout-date-abc.jsonl"
    selected.write_text("first")
    kept = folder / "rollout-date-other.jsonl"
    kept.write_text("other")
    remove_session_codex_rollouts(tmp_path, tenant, principal, ("abc",))
    assert not selected.exists() and kept.read_text() == "other"

    remove_user_codex_home(tmp_path, tenant, principal)
    assert not home.exists()
    redirected = new_id()
    users = tmp_path / "tenants" / str(tenant) / "users"
    users.mkdir(parents=True, exist_ok=True)
    real = users / str(principal)
    real.mkdir(exist_ok=True)
    (users / str(redirected)).symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError):
        user_codex_home(tmp_path, tenant, redirected)


def test_codex_usage_resume_replay_and_budget(database, fake_codex_env):
    """复现真实 CLI 两次调用、重复通知、旧线程回放及累计超限。"""
    binary, scenario, _, overload = fake_codex_env
    settings = CodexSettings(enabled=True, codex_bin=str(binary))
    principal, tenant, _, _, session = _create_codex_stack(database, budgets={"max_tokens": 200})
    overload(1)
    for index, (baseline, usage, expected, status) in enumerate([
        (0, [(55, 55), (55, 55), (105, 160)], 160, "completed"),
        (160, [(105, 265)], 105, "completed"),
        (265, [(120, 385), (120, 505)], 240, "failed"),
    ]):
        scenario(mode="metered", usage=usage, baseline=baseline)
        with database() as db:
            run, _ = create_run(db, principal, tenant.id, session.id, message="measure",
                                idempotency_key=f"meter-{index}")
            run_id = run.id
        asyncio.run(_claim_and_run_async(database, settings))
        with database() as db:
            result = db.get(RunRecord, run_id)
            assert result.status == status
            if status == "failed":
                assert result.error_code == "budget_exhausted"
            row = db.scalar(select(RunTrajectoryRecord).where(RunTrajectoryRecord.run_id == run_id))
            assert row.usage["total_tokens"] == row.run_total_tokens == expected
        with database() as db:
            events = [e for e in list_events(db, principal, tenant.id, run_id, 0)
                      if e.event_type == "usage.updated"]
            assert len(events) == len(set(usage))
            assert events[-1].payload["run_total_tokens"] == expected


def test_usage_tracker_preserves_breakdown_and_flags_uncertain_totals():
    from nexus_runtimes.adapters.codex.usage import CodexUsageTracker

    def counts(n):
        return {"tokenUsage": {"total": {
            "inputTokens": 80 * n, "cachedInputTokens": 30 * n, "outputTokens": 20 * n,
            "reasoningOutputTokens": 10 * n, "totalTokens": 100 * n,
        }, "last": {"totalTokens": 100}}}

    tracker = CodexUsageTracker(resumed=True)
    tracker.seed(counts(10))
    assert tracker.update(counts(11))["total_tokens"] == 100
    assert tracker.update(counts(11)) is None
    assert tracker.update(counts(13)) == {
        "input_tokens": 240, "output_tokens": 60, "cached_tokens": 90,
        "uncached_input_tokens": 150, "total_tokens": 300, "reasoning_tokens": 30,
    }
    assert tracker.update(counts(12)) is None
    assert tracker.incomplete and tracker.usage["total_tokens"] == 300
    missing = CodexUsageTracker(resumed=True)
    assert missing.update(counts(20))["total_tokens"] == 100
    assert missing.incomplete


def test_rpc_backoff_shares_one_deadline(monkeypatch):
    """明确过载时的退避时间不能越过请求剩余预算。"""
    from nexus_runtimes.adapters.codex.client import AsyncCodexAppServerClient, CodexAppServerError

    client = AsyncCodexAppServerClient()
    attempts = []

    async def overloaded(*args, **kwargs):
        attempts.append(1)
        raise CodexAppServerError(-32001, "overloaded")

    monkeypatch.setattr(client, "_request_once", overloaded)
    with pytest.raises(TimeoutError):
        asyncio.run(client.request("thread/start", timeout=0.03, base_backoff_seconds=1))
    assert len(attempts) == 1


def test_resume_keeps_binding_until_confirmed_replacement(database, fake_codex_env):
    """临时失败不重建，二次失败不删除，只有成功替换才发出重建事件。"""
    binary, scenario, state, _ = fake_codex_env
    settings = CodexSettings(enabled=True, codex_bin=str(binary))
    principal, tenant, _, _, session = _create_codex_stack(database)
    missing = "no rollout found for thread id thr_1"
    cases = [
        ({}, "completed"),
        ({"resume_error": "401 unauthorized"}, "failed"),
        ({"resume_error": "no rollout found for thread id other"}, "failed"),
        ({"wrong_id": True}, "failed"),
        ({"resume_error": missing, "auth_error": True}, "failed"),
        ({"resume_error": missing}, "completed"),
    ]
    for index, (options, expected) in enumerate(cases):
        scenario(emit_tools=False, **options)
        with database() as db:
            run, _ = create_run(db, principal, tenant.id, session.id, message="follow up",
                                idempotency_key=f"resume-{index}")
            run_id = run.id
        asyncio.run(_claim_and_run_async(database, settings))
        with database() as db:
            assert db.get(RunRecord, run_id).status == expected
            binding = db.scalar(select(RuntimeSessionBindingRecord).where(
                RuntimeSessionBindingRecord.session_id == session.id))
            assert binding.external_session_id == ("thr_2" if index == 5 else "thr_1")
        with database() as db:
            events = list_events(db, principal, tenant.id, run_id, 0)
            assert sum(e.event_type == "runtime.thread_restarted" for e in events) == (index == 5)
    calls = state()["calls"]
    turns = [c["params"] for c in calls if c["method"] == "turn/start"]
    assert len(turns) == 2 and "prior_conversation_transcript" in turns[-1]["input"][0]["text"]
    assert all("prior_conversation_transcript" not in c["params"].get("developerInstructions", "")
               for c in calls)


@pytest.mark.parametrize("failure", ["race", "rollback"])
def test_codex_replacement_fenced_and_transactional(database, fake_codex_env, monkeypatch, failure):
    """隔离运行期间的绑定变化与替换事务落库失败，均不得启动未绑定的 Turn。"""
    from nexus_platform.runs.store import DurableRuntimeStore
    from nexus_platform.sessions import codex_bindings

    binary, scenario, state, _ = fake_codex_env
    settings = CodexSettings(enabled=True, codex_bin=str(binary))
    principal, tenant, _, _, session = _create_codex_stack(database)
    with database() as db, db.begin():
        codex_bindings.upsert_codex_binding(db, session.id, "old")
    scenario(fail_resume=True)
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="inspect", idempotency_key="replace")
        run_id = run.id
    if failure == "race":
        commit = DurableRuntimeStore.commit_codex_binding

        async def competing_write(self, *args, **kwargs):
            with database() as db, db.begin():
                codex_bindings.upsert_codex_binding(db, session.id, "winner")
            return await commit(self, *args, **kwargs)

        monkeypatch.setattr(DurableRuntimeStore, "commit_codex_binding", competing_write)
    else:
        upsert = codex_bindings.upsert_codex_binding

        def fail_after_write(db, *args, **kwargs):
            upsert(db, *args, **kwargs)
            db.flush()
            raise OSError("simulated storage failure")

        monkeypatch.setattr(codex_bindings, "upsert_codex_binding", fail_after_write)

    asyncio.run(_claim_and_run_async(database, settings))
    with database() as db:
        binding = codex_bindings.get_codex_binding(db, session.id)
        assert binding.external_session_id == ("winner" if failure == "race" else "old")
        assert db.get(RunRecord, run_id).status in {"failed", "interrupted"}
    with database() as db:
        assert not any(e.event_type == "runtime.thread_restarted"
                       for e in list_events(db, principal, tenant.id, run_id, 0))
    assert not any(c["method"] == "turn/start" for c in state()["calls"])


def test_runtime_switch_rebuilds_from_authorized_history(database, fake_codex_env):
    """往返切换保留消息，不能恢复缺失中间 Native 回复的 Codex 线程。"""
    from nexus_core.runtime import ModelChunk
    from nexus_platform.agents.service import update_agent
    from nexus_platform.sessions.codex_bindings import get_codex_binding

    binary, scenario, state, _ = fake_codex_env
    settings = CodexSettings(enabled=True, codex_bin=str(binary))
    principal, tenant, profile, agent, session = _create_codex_stack(database)
    seen = []

    class Model:
        async def stream(self, request):
            seen.append([m.content for m in request.messages])
            yield ModelChunk("text", text="native-response")
            yield ModelChunk("done", finish_reason="stop")

        async def close(self):
            pass

    for i, runtime in enumerate(("native", "codex", "native", "codex")):
        with database() as db:
            update_agent(db, principal, tenant.id, agent.id, name=agent.name, description=agent.description,
                         runtime_type=runtime, instructions=agent.instructions, model_profile_id=profile.id,
                         budgets=agent.budgets, bindings=[])
        scenario(answer="codex-response", emit_tools=False)
        with database() as db:
            run, _ = create_run(db, principal, tenant.id, session.id, message=f"query-{i}",
                                idempotency_key=f"switch-{i}")
        asyncio.run(_claim_and_run_async(database, settings, model_factory=lambda _: Model()))
        with database() as db:
            result = db.get(RunRecord, run.id)
            assert result.status == "completed", result.error_code
            if runtime == "codex":
                caps = get_codex_binding(db, session.id).recovery_capabilities
                assert caps["confirmed"]["sequence"] == (i + 1) * 2
                assert "pending_run" not in caps
    assert "codex-response" in seen[-1]
    calls = state()["calls"]
    assert not any(c["method"] == "thread/resume" for c in calls)
    turns = [c["params"]["input"] for c in calls if c["method"] == "turn/start"]
    assert len(turns) == 2
    assert turns[-1][0]["text"].count("native-response") == 2
    assert turns[-1][-1]["text"] == "query-3"


def test_queued_prompts_and_missing_confirmation(database, fake_codex_env):
    """后续排队消息不能提前发送，缺少终态确认的线程不能恢复。"""
    from nexus_platform.sessions.codex_bindings import get_codex_binding

    binary, scenario, state, _ = fake_codex_env
    settings = CodexSettings(enabled=True, codex_bin=str(binary))
    principal, tenant, _, _, session = _create_codex_stack(database)
    scenario(emit_tools=False)
    for i in range(2):
        with database() as db:
            create_run(db, principal, tenant.id, session.id, message=f"queued-{i}", idempotency_key=f"q-{i}")
    asyncio.run(_claim_and_run_async(database, settings))
    with database() as db, db.begin():
        binding = get_codex_binding(db, session.id)
        assert binding.recovery_capabilities["confirmed"]["sequence"] == 3
        binding.recovery_capabilities = {"pending_run": "unknown"}
    asyncio.run(_claim_and_run_async(database, settings))
    calls = state()["calls"]
    assert not any(c["method"] == "thread/resume" for c in calls)
    turns = [c["params"]["input"] for c in calls if c["method"] == "turn/start"]
    assert len(turns) == 2
    for i, turn in enumerate(turns):
        assert turn[-1]["text"] == f"queued-{i}"
        assert str(turn).count(f"queued-{i}") == 1
    assert "queued-1" not in str(turns[0])


@pytest.mark.parametrize("truncated", [False, True])
def test_branch_rebuilds_after_parent_advances(database, fake_codex_env, truncated):
    """截断分支及创建后父线程继续对话的完整分支，首轮必须按当时的上界重建。"""
    binary, scenario, state, _ = fake_codex_env
    settings = CodexSettings(enabled=True, codex_bin=str(binary))
    principal, tenant, _, _, session = _create_codex_stack(database)

    def send(target, text):
        scenario(emit_tools=False, answer=text + "-answer")
        with database() as db:
            create_run(db, principal, tenant.id, target, message=text, idempotency_key=text)
        asyncio.run(_claim_and_run_async(database, settings))

    send(session.id, "before")
    with database() as db:
        tail = db.scalar(select(MessageRecord.id).where(
            MessageRecord.session_id == session.id).order_by(MessageRecord.sequence.desc()))
    if truncated:
        send(session.id, "after")
    with database() as db:
        branch = UUID(fork_at_message(db, principal, tenant.id, session.id, tail)["id"])
    if not truncated:
        send(session.id, "after")
    send(branch, "branch")
    calls = state()["calls"]
    assert not any(c["method"] == "thread/fork" for c in calls)
    inputs = [c["params"]["input"] for c in calls if c["method"] == "turn/start"]
    assert len(inputs) == 3
    assert "before-answer" in str(inputs[-1]) and "after" not in str(inputs[-1])


@pytest.mark.parametrize("completed", [True, False])
def test_codex_compaction_lifecycle(database, fake_codex_env, completed):
    """压缩不额外请求模型，不虚构压缩前后用量，未完成记录收敛为中断。"""
    binary, scenario, _, _ = fake_codex_env
    settings = CodexSettings(enabled=True, codex_bin=str(binary))
    principal, tenant, _, _, session = _create_codex_stack(database)
    scenario(emit_tools=False, compaction=["item/started"] * 2 + ["item/completed"] * (2 if completed else 0))
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="compact", idempotency_key="compact")
    asyncio.run(_claim_and_run_async(database, settings))
    with database() as db:
        events = list_events(db, principal, tenant.id, run.id, 0)
        pair = [e for e in events if e.event_type.startswith("context.compaction.")]
        assert [e.event_type for e in pair] == ["context.compaction.started", "context.compaction.finished"]
        assert pair[0].payload["operation_id"] == pair[1].payload["operation_id"]
        assert pair[1].payload["status"] == ("completed" if completed else "failed")
        assert "tokens_after" not in pair[1].payload
        assert [e.payload["context_input_tokens"] for e in events if e.event_type == "model.completed"] == [200]
    with database() as db:
        records = list(db.scalars(select(RunTrajectoryRecord).where(RunTrajectoryRecord.run_id == run.id)))
        assert sorted(r.purpose for r in records) == ["assistant", "context_compaction"]
        operation = next(r for r in records if r.purpose == "context_compaction")
        assert operation.status == pair[1].payload["status"] and not operation.usage


@pytest.mark.parametrize("mode", ["approval_command", "approval_patch"])
def test_automation_forces_read_only_across_thread_and_approval(database, fake_codex_env, mode):
    """普通智能体执行只读自动化时，线程和反向审批都必须采用只读限制。"""
    binary, scenario, state, _ = fake_codex_env
    settings = CodexSettings(enabled=True, codex_bin=str(binary), network_access=True)
    principal, tenant, _, _, session = _create_codex_stack(database)
    scenario(mode=mode, command="pytest tests/")
    with database() as db:
        create_run(db, principal, tenant.id, session.id, message="inspect", idempotency_key=mode,
                   automation_context={"permission_level": "read_only"})
    asyncio.run(_claim_and_run_async(database, settings))
    data = state()
    assert 'sandbox_mode="read-only"' in data["last_argv"]
    assert 'approval_policy="never"' in data["last_argv"]
    assert data["approval_decisions"] == ["decline"]


def test_concurrent_login_homes_atomically_share_credentials(tmp_path):
    """并发会话共享登录来源时原子替换凭据，结束一个 Run 不删除另一个 Run 的文件。"""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from nexus_platform.sessions.codex_bindings import user_codex_home
    from nexus_worker.codex import _login_file

    source = tmp_path / "login"
    source.mkdir()
    original = source / "auth.json"
    original.write_text("fixture")
    tenant = new_id()
    identities = [new_id(), new_id(), new_id()]
    barrier = Barrier(len(identities), timeout=10)

    def simulate(principal):
        home = user_codex_home(tmp_path, tenant, principal)
        home.mkdir(parents=True)
        auth = home / "auth.json"
        marker = str(principal)
        with _login_file(source, home):
            assert auth.read_text() == "fixture"
            if os.name == "posix":
                assert stat.S_IMODE(auth.stat().st_mode) == 0o600
            auth.write_text(marker)
            barrier.wait()
            assert auth.read_text() == marker and original.read_text() == "fixture"
        # 文件登录常驻，不再按 Run 删除。
        assert auth.read_text() == marker
        return marker

    with ThreadPoolExecutor(max_workers=len(identities)) as pool:
        assert list(pool.map(simulate, identities)) == list(map(str, identities))
    assert original.read_text() == "fixture"

    # 同一用户并发 Run 都写出完整文件，不留下临时文件。
    shared = user_codex_home(tmp_path, tenant, identities[0])
    (shared / "auth.json").write_text("old")

    def replace(_):
        with _login_file(source, shared):
            assert shared.joinpath("auth.json").read_text() == "fixture"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(replace, range(4)))
    assert (shared / "auth.json").read_text() == "fixture"
    assert not list(shared.glob(".auth-*.tmp"))


def test_usage_rollbacks_and_invalid_fields_do_not_reduce_checkpoint():
    """迟到的基线不覆盖新位置，重置和损坏的计数不得无声归零。"""
    from nexus_runtimes.adapters.codex.usage import CodexUsageTracker

    def report(number):
        return {"tokenUsage": {"total": {"totalTokens": number}, "last": {"totalTokens": 10}}}

    tracker = CodexUsageTracker(resumed=True)
    tracker.seed(report(100))
    tracker.seed(report(80))
    assert tracker.update(report(110))["total_tokens"] == 10
    assert tracker.update(report(5)) is None
    assert tracker.checkpoint() == {"calls": 1, "incomplete": True, "thread_total": 110, "turn_tokens": 10}
    for invalid in (None, {}, {"last": {"totalTokens": True}}, {"last": {"inputTokens": -1}},
                    {"last": {"inputTokens": 3, "outputTokens": 2, "cachedInputTokens": 4}}):
        tracker = CodexUsageTracker(resumed=False)
        assert tracker.update({"tokenUsage": invalid}) is None
        assert tracker.incomplete and tracker.checkpoint()["turn_tokens"] is None


@pytest.mark.parametrize("usage", [[], [(10, 10), (5, 5)]])
def test_missing_usage_is_not_zero_cost_success(database, fake_codex_env, usage):
    """强制预算下缺报或重置会失败，事件、轨迹和检查点保留已知消耗。"""
    from nexus_platform.persistence.models import NativeRunStateRecord

    binary, scenario, _, _ = fake_codex_env
    principal, tenant, _, _, session = _create_codex_stack(database)
    scenario(mode="metered", usage=usage)
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="charge", idempotency_key="charge")
    asyncio.run(_claim_and_run_async(database, CodexSettings(enabled=True, codex_bin=str(binary))))
    with database() as db:
        assert db.get(RunRecord, run.id).status == "failed"
        row = db.scalar(select(RunTrajectoryRecord).where(RunTrajectoryRecord.run_id == run.id))
        checkpoint = row.response_snapshot["usage_checkpoint"]
        progress = db.get(NativeRunStateRecord, run.id).progress
        assert progress["state"]["codex_usage"] == checkpoint
        assert checkpoint["incomplete"] and checkpoint["turn_tokens"] == (10 if usage else None)
        assert row.usage.get("total_tokens") == checkpoint["turn_tokens"]
    with database() as db:
        assert sum(e.event_type == "runtime.usage_incomplete"
                   for e in list_events(db, principal, tenant.id, run.id, 0)) == 1


def test_mixed_usage_does_not_double_charge_legacy_notification():
    """旧式 last 后收到相同累计通知时，保留下界并只计入后续明确增量。"""
    from nexus_runtimes.adapters.codex.usage import CodexUsageTracker

    tracker = CodexUsageTracker(resumed=False)
    last = {"totalTokens": 10}
    assert tracker.update({"tokenUsage": {"last": last}})["total_tokens"] == 10
    assert tracker.update({"tokenUsage": {"last": last, "total": last}}) is None
    assert tracker.incomplete
    assert tracker.update({"tokenUsage": {"last": last, "total": {"totalTokens": 20}}})["total_tokens"] == 20


@pytest.mark.parametrize("timing", ["before_prepare", "before_resume"])
def test_codex_skips_resident_memory_on_resume(database, fake_codex_env, monkeypatch, timing):
    """Codex 默认模式不注入常驻记忆；撤权后的记忆既不影响线程恢复，也不会回灌到新请求。"""
    from nexus_platform.persistence.models import MemoryEntryRecord
    from nexus_worker.codex import _DbCodexSessionBinding
    from test_memory_snapshot import _publish

    binary, scenario, state, _ = fake_codex_env
    settings = CodexSettings(enabled=True, codex_bin=str(binary))
    principal, tenant, _, _, session = _create_codex_stack(database, mode="original")
    scenario(answer="tainted-reply", emit_tools=False)
    with database() as db:
        first, _ = create_run(db, principal, tenant.id, session.id, message="first", idempotency_key="first")
    _publish(database, first, "private-title", "private-body", kind="preference")
    asyncio.run(_claim_and_run_async(database, settings))
    previous = state()["calls"]
    assert "private-body" not in str([c for c in previous if c["method"] == "turn/start"])

    def revoke():
        with database() as db, db.begin():
            db.scalar(select(MemoryEntryRecord)).enabled = False

    if timing == "before_prepare":
        revoke()
    else:
        load = _DbCodexSessionBinding.load

        async def revoke_before_load(self):
            revoke()
            return await load(self)

        monkeypatch.setattr(_DbCodexSessionBinding, "load", revoke_before_load)
    scenario(answer="safe", emit_tools=False)
    with database() as db:
        second, _ = create_run(db, principal, tenant.id, session.id, message="second", idempotency_key="second")
    asyncio.run(_claim_and_run_async(database, settings))
    calls = state()["calls"][len(previous):]
    assert any(c["method"] == "thread/resume" for c in calls)
    assert "private-body" not in str(calls) and "tainted-reply" not in str(calls)
    with database() as db:
        assert db.get(RunRecord, second.id).status == "completed"


def test_queued_codex_run_never_migrates_implicitly(database, fake_codex_env):
    """排队期间切换智能体类型时不把已冻结的请求转交给另一执行器。"""
    from nexus_platform.agents.service import update_agent

    binary, _, state, _ = fake_codex_env
    principal, tenant, model, agent, session = _create_codex_stack(database)
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="old", idempotency_key="queued")
    with database() as db:
        update_agent(db, principal, tenant.id, agent.id, name=agent.name, description=agent.description,
                     runtime_type="native", instructions=agent.instructions, model_profile_id=model.id,
                     budgets=agent.budgets, bindings=[])
    asyncio.run(_claim_and_run_async(database, CodexSettings(enabled=True, codex_bin=str(binary)),
                                     model_factory=lambda _: pytest.fail("unexpected native execution")))
    with database() as db:
        assert db.get(RunRecord, run.id).error_code == "runtime_capability_unavailable"
    assert not state()["calls"]


def test_codex_authoring_enabled_without_extra_isolation_config(database, fake_codex_env):
    """启用 Codex 后无需 isolated_skills 或 write_tenants 配置即可正常启动。"""
    binary, _, state, _ = fake_codex_env
    principal, tenant, _, _, session = _create_codex_stack(database, tools=("manage_skill", "save_skill"))
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="hello", idempotency_key="simple-codex")
    settings = CodexSettings(enabled=True, codex_bin=str(binary))
    asyncio.run(_claim_and_run_async(database, settings))
    with database() as db:
        row = db.get(RunRecord, run.id)
        assert row.status == "completed", (row.error_code, row.error_details)
    assert state()["calls"]


@pytest.mark.skipif(sys.platform != "linux", reason="Only Linux CLI versions verified")
@pytest.mark.parametrize("ack", ["turn_1", "expired", "lost"])
def test_codex_steer_receipt(database, fake_codex_env, monkeypatch, ack):
    """真实 Worker 只在匹配的回执后持久化一条用户消息。"""
    from nexus_platform.runs import directives
    from nexus_platform.runs.store import DurableRuntimeStore
    from nexus_platform.persistence.models.event import RunEventRecord
    from nexus_platform.errors import Conflict

    binary, scenario, _, _ = fake_codex_env
    scenario(mode="steer", ack=ack)
    principal, tenant, _, _, session = _create_codex_stack(database)
    settings = CodexSettings(enabled=True, codex_bin=str(binary), auth_mode="model_profile", steer=True)
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="start", idempotency_key="start")
    from nexus_api.schemas.platform import RunView
    assert RunView.model_validate(run, from_attributes=True).runtime_type == "codex"
    if ack == "lost":
        from nexus_runtimes.adapters.codex.client import AsyncCodexAppServerClient
        request = AsyncCodexAppServerClient.request

        async def lose_ack(client, method, *args, **kwargs):
            result = await request(client, method, *args, **kwargs)
            if method == "turn/steer":
                assert kwargs["overload_retries"] == 0
                raise TimeoutError
            return result

        monkeypatch.setattr(AsyncCodexAppServerClient, "request", lose_ack)
    receipts = []
    emit = DurableRuntimeStore.emit

    async def submit_on_ready(store, kind, payload):
        await emit(store, kind, payload)
        if kind == "runtime.steer_ready":
            with database() as db:
                for _ in range(2):
                    receipts.append(directives.submit(db, principal, tenant.id, run.id, "change scope", "key").id)
                with pytest.raises(Conflict):
                    directives.submit(db, principal, tenant.id, run.id, "changed", "key")

    monkeypatch.setattr(DurableRuntimeStore, "emit", submit_on_ready)
    asyncio.run(_claim_and_run_async(database, settings))
    assert len(receipts) == 2 and receipts[0] == receipts[1]
    with database() as db:
        events = db.scalars(select(RunEventRecord).where(
            RunEventRecord.run_id == run.id).order_by(RunEventRecord.sequence)).all()
        assert [e.event_type for e in events if e.payload.get("directive_id") == str(receipts[0])] == [
            "input.queued", "input.dispatching", "input.injected" if ack == "turn_1" else "input.failed"]
        assert (db.get(MessageRecord, receipts[0]) is not None) == (ack == "turn_1")
        assert db.get(RunRecord, run.id).status == "completed"


@pytest.mark.parametrize("auth,protocol", [
    ("model_profile", "openai_chat_completions"), ("model_profile", "anthropic_messages"),
])
def test_custom_profile_uses_private_bridge(database, fake_codex_env, auth, protocol):
    """子进程仅收到本地模型路由。"""
    from nexus_worker.codex_check import inspect_run

    binary, _, state, _ = fake_codex_env
    principal, tenant, _, _, session = _create_codex_stack(database, protocol=protocol)
    settings = CodexSettings(enabled=True, codex_bin=str(binary), auth_mode=auth)
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="private-input", idempotency_key="protocol")
    asyncio.run(_claim_and_run_async(database, settings))
    assert "127.0.0.1" in str(state()["last_argv"])
    assert "api.example.invalid" not in str(state()["last_argv"])
    with database() as db:
        row = db.get(RunRecord, run.id)
        assert row.status == "completed"
        assert inspect_run(db, run.id, settings) == {
            "recorded": {}, "model_started": True, "current_protocol": protocol,
            "uses_custom_provider": True, "uses_bridge": True,
        }
        assert inspect_run(db, new_id(), settings) == {"error": "codex_run_not_found"}


@pytest.mark.parametrize("method,phase,hold", [
    ("initialize", "initialize", False), ("thread/start", "thread", False),
    ("turn/start", "turn_start", False), ("initialize", "initialize", True),
])
def test_transport_diagnostics_are_bounded_and_safe(database, fake_codex_env, caplog, method, phase, hold):
    """保留自然退出码，不将仍存活的进程标为已退出，不回显 stderr。"""
    from nexus_worker.codex_check import inspect_run
    from nexus_platform.persistence.models import RunEventRecord

    binary, scenario, state, _ = fake_codex_env
    scenario(exit_at=method, hold_open=hold, stderr_secret="secret-on-stderr")
    principal, tenant, _, _, session = _create_codex_stack(database)
    settings = CodexSettings(enabled=True, codex_bin=str(binary))
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="private-input", idempotency_key="closed")
    asyncio.run(asyncio.wait_for(_claim_and_run_async(database, settings), timeout=5))
    expected = {"phase": phase, "diagnostic": "configuration",
                "reason": "codex_stream_closed" if hold else "codex_process_exited"}
    if not hold:
        expected["exit_code"] = 17
    assert [c["method"] for c in state()["calls"]].count(method) == 1
    with database() as db:
        row = db.get(RunRecord, run.id)
        assert row.status == row.error_code == "interrupted"
        assert row.error_details == expected
        event = db.scalar(select(RunEventRecord).where(
            RunEventRecord.run_id == run.id, RunEventRecord.event_type == "run.interrupted"))
        assert event.payload["error_details"] == expected
        report = inspect_run(db, run.id, settings)
        assert report["recorded"] == expected
        assert report["model_started"] == (method == "turn/start")
        for private in ("private-endpoint-value", "secret-on-stderr", "api.example.invalid", "private-input"):
            assert private not in str((caplog.text, event.payload, report))


def test_worker_codex_check_isolated_handshake(fake_codex_env):
    from nexus_worker.codex_check import check_handshake
    from nexus_worker.codex import profile_provider_args

    binary, scenario, state, _ = fake_codex_env
    settings = CodexSettings(enabled=True, codex_bin=str(binary))
    result = asyncio.run(check_handshake(settings))
    assert result["version"] == "0.167.2" and result["initialize"] == "ok"
    assert result["declared"] == {"isolated_skills": False, "steer": False}
    assert result["features"]["memories"] is False
    assert [c["method"] for c in state()["calls"]] in (["initialize"], ["initialize", "initialized"])
    assert 'model_providers.nexus_provider.wire_api="responses"' in state()["last_argv"]
    assert "features.memories=false" in state()["last_argv"]
    assert "NEXUS_MCP_BEARER_TOKEN" not in state()["last_env_keys"]
    assert not Path(state()["home"]).exists()
    assert profile_provider_args("", "openai_chat_completions") == []
    assert 'model_providers.nexus_provider.wire_api="responses"' in profile_provider_args("http://localhost", None)
    scenario(exit_at="initialize")
    failed = asyncio.run(check_handshake(settings))
    assert failed["version"] == "0.167.2" and failed["error"] == "transport_closed"
    assert failed["exit_code"] == 17 and failed["diagnostic"] == "configuration"


@pytest.mark.skipif(not os.getenv("NEXUS_TEST_CODEX_BIN"), reason="requires an explicit local CLI")
@pytest.mark.parametrize("mode", ["original", "custom"])
def test_worker_real_cli_profile(database, tmp_path, monkeypatch, mode):
    """真实 Worker 与真实 CLI 使用合成凭据向本机 Responses 服务发起完整一轮。"""
    import threading
    from http.server import ThreadingHTTPServer
    from test_codex_cli import _Responses
    from nexus_worker.codex_check import check_handshake

    class LocalResponses(_Responses):
        def do_POST(self):
            if (self.path == "/v1/responses" and
                    self.headers.get("Authorization") == "Bearer local-fixture-only"):
                self.server.received.set()
            super().do_POST()

    monkeypatch.setattr("nexus_worker.codex.workspace_root", lambda: tmp_path / "worker space")
    settings = CodexSettings(enabled=True, codex_bin=os.environ["NEXUS_TEST_CODEX_BIN"],
                             auth_mode="model_profile", network_access=True)
    assert asyncio.run(check_handshake(settings)).get("initialize") == "ok"
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalResponses) as server:
        server.first_request = False
        server.prompt_checks = []
        server.received = threading.Event()
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            principal, tenant, _, _, session = _create_codex_stack(
                database, base_url=f"http://127.0.0.1:{server.server_port}/v1", mode=mode)
            with database() as db:
                run, _ = create_run(db, principal, tenant.id, session.id, message="hi", idempotency_key="local")
            asyncio.run(asyncio.wait_for(_claim_and_run_async(
                database, settings, resolver=StaticCredentialResolver("local-fixture-only")), timeout=45))
            with database() as db:
                row = db.get(RunRecord, run.id)
                assert row.status == "completed", (row.error_code, row.error_details)
                assert server.received.is_set()
                assert server.prompt_checks
                for role, environment, permissions, references in server.prompt_checks:
                    assert role == (mode == "custom")
                    # 两种模式都由 CLI 生成环境和权限说明。
                    assert environment and permissions
                    if mode == "custom":
                        assert not references
        finally:
            server.shutdown()
            worker.join()


@pytest.mark.parametrize("protocol", ["openai_chat_completions", "anthropic_messages"])
@pytest.mark.skipif(not os.getenv("NEXUS_TEST_CODEX_BIN"), reason="requires an explicit local CLI")
@pytest.mark.parametrize("mode", ["original", "custom"])
def test_cli_model_bridge(database, tmp_path, monkeypatch, protocol, mode):
    """真实 CLI、Worker 与 Native 序列化器，供应商 HTTP 使用隔离夹具。"""
    import httpx
    from nexus_platform.persistence.models import ModelProfileRecord
    requests = []

    def respond(req):
        requests.append(json.loads(req.content))
        if protocol == "openai_chat_completions":
            assert req.headers["authorization"] == "Bearer local-fixture-only"
            if len(requests) == 1:
                return httpx.Response(200, json={"id":"first", "model":"fixture", "object":"chat.completion",
                    "created":1, "choices":[{"index":0, "finish_reason":"tool_calls",
                    "message":{"role":"assistant", "content":None, "tool_calls":[{"type":"function",
                    "id":"call_test", "function":{"name":"fixture_only","arguments":"{}"}}]}}],
                    "usage":{"prompt_tokens":10, "completion_tokens":2, "total_tokens":12}})
            return httpx.Response(200, json={"id":"resp", "model":"fixture", "object":"chat.completion",
                "created":1, "choices":[{"index":0, "finish_reason":"stop",
                "message":{"role":"assistant", "content":"bridge-ok"}}],
                "usage":{"prompt_tokens":17, "completion_tokens":3, "total_tokens":20}})
        assert req.headers["x-api-key"] == "local-fixture-only"
        if len(requests) == 1:
            return httpx.Response(200, json={"type":"message", "role":"assistant", "stop_reason":"tool_use",
                "content":[{"type":"tool_use","id":"call_test","name":"fixture_only","input":{}}],
                "usage":{"input_tokens":10,"output_tokens":2}})
        return httpx.Response(200, json={"type":"message", "role":"assistant", "stop_reason":"end_turn",
            "content":[{"type":"text","text":"bridge-ok"}],"usage":{"input_tokens":17,"output_tokens":3}})

    monkeypatch.setattr("nexus_runtimes.native.models.factory.provider_client",
                        lambda *a, **kw: httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    monkeypatch.setattr("nexus_worker.codex.workspace_root", lambda: tmp_path / "worker space")
    settings = CodexSettings(enabled=True, codex_bin=os.environ["NEXUS_TEST_CODEX_BIN"])
    principal, tenant, model, _, session = _create_codex_stack(database, protocol=protocol, mode=mode)
    with database() as db, db.begin():
        profile = db.get(ModelProfileRecord, model.id)
        profile.options = {**profile.options, "stream":False}
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="hi", idempotency_key="local")
    asyncio.run(asyncio.wait_for(_claim_and_run_async(
        database, settings, resolver=StaticCredentialResolver("local-fixture-only")), timeout=35))
    with database() as db:
        row = db.get(RunRecord, run.id)
        assert row.status == "completed", (row.error_code, row.error_details, len(requests))
        payload = str(requests[0])
        assert "Follow the Nexus" not in payload
        assert "Filesystem sandboxing" in payload
        assert "<environment_context>" in payload
        if mode == "custom":
            assert "Write clean code inside the workspace." in payload
            assert "Personal workspace root is current working directory (`.`)" in payload
            assert f"{session.id}/outputs" in payload
            assert "## Tools" not in requests[0]["messages"][0]["content"]
        assert "hi" in str(requests[0]["messages"])
        assert db.scalar(select(MessageRecord).where(MessageRecord.run_id == run.id,
                         MessageRecord.role == "assistant")).content == "bridge-ok"
        assert len(requests) == 2 and "call_test" in str(requests[1]["messages"][-1])
        traces = list(db.scalars(select(RunTrajectoryRecord).where(
            RunTrajectoryRecord.run_id == run.id).order_by(RunTrajectoryRecord.sequence)))
        assert [trace.run_total_tokens for trace in traces] == [12, 32]
        assert [trace.usage["total_tokens"] for trace in traces] == [12, 20]
        assert all(trace.status == "completed" and trace.request_snapshot["source"] == "model_bridge"
                   for trace in traces)
        assert "local-fixture-only" not in str([trace.request_snapshot for trace in traces])
        assert traces[0].request_snapshot["tools"]
        assert traces[0].response_snapshot["tool_calls"][0]["id"] == "call_test"
        assert "call_test" in str(traces[1].request_snapshot["messages"])
        assert traces[1].response_snapshot["text"] == "bridge-ok"


def test_codex_mcp_skill_scope(database):
    """临时令牌仅能读取同一智能体下的技能。进度检查点保留鉴权，撤销后旧上下文拒绝。"""
    from nexus_core.runtime import RuntimeProgress
    from nexus_platform.errors import Forbidden
    from nexus_platform.mcp.run_tokens import issue_run_mcp_token, resolve_run_mcp_token, revoke_run_mcp_token, invoke_skill
    from nexus_platform.runs.store import DurableRuntimeStore
    from nexus_platform.skills import private
    names = ("load_skill", "read_skill_file", "search_skills")
    from dataclasses import replace
    from uuid import uuid4
    from nexus_platform.mcp.stateless import _dispatch
    principal, tenant, model, agent, session = _create_codex_stack(database, tools=names)
    with database() as db:
        other = create_agent(db, principal, tenant.id, name="Other", description="Other agent",
                             runtime_type="codex", instructions="Test", model_profile_id=model.id,
                             budgets={"max_tokens": 100000}, bindings=[])
        run, _ = create_run(db, principal, tenant.id, session.id, message="read", idempotency_key="skill-read")
    with database() as db, db.begin():
        row = db.get(RunRecord, run.id)
        row.status, row.lease_owner = "running", "worker"
        row.lease_until = utc_now() + timedelta(minutes=1)
        db.info["skill_draft_session"] = session.id
        private.create(db, tenant.id, run.principal_id,
                       "---\nname: sample\ndescription: Find example files\n---\nUse the sample files.",
                       {"refs/example.md": "attachment"}, agent_id=agent.id)
        private.save(db, tenant.id, run.principal_id, "sample", agent_id=agent.id)
        db.info["skill_draft_session"] = session.id
        private.create(db, tenant.id, run.principal_id,
                       "---\nname: hidden\ndescription: Find other example files\n---\nPrivate.",
                       agent_id=other.id)
        private.save(db, tenant.id, run.principal_id, "hidden", agent_id=other.id)
        token = issue_run_mcp_token(db, run.id, allowlist=names)
        db.flush()
        DurableRuntimeStore._store_progress(db, row, RuntimeProgress())
    with database() as db:
        scope = resolve_run_mcp_token(db, run.id, token)
    hits = asyncio.run(_dispatch(database, scope, "search_skills", {"query": "example"})).data
    assert "sample" in hits and "hidden" not in hits
    long_scope = replace(scope, run_id=None, token_digest=None)
    assert "sample" not in asyncio.run(_dispatch(database, long_scope, "search_skills", {"query": "example"})).data
    for invalid in (replace(scope, tenant_id=uuid4()), replace(scope, owner_id=uuid4())):
        with pytest.raises(Forbidden):
            invoke_skill(database, invalid, "load_skill", {"name": "sample"})
    with pytest.raises(Forbidden):
        invoke_skill(database, scope, "load_skill", {"name": "hidden"})
    assert "Use the sample" in invoke_skill(database, scope, "load_skill", {"name": "sample"}).data
    assert "attachment" in invoke_skill(database, scope, "read_skill_file",
                                        {"name": "sample", "path": "refs/example.md"}).data
    with database() as db, db.begin():
        assert any(d["kind"] == "skill" for d in db.get(RunRecord, run.id).context_manifest["dependencies"])
        revoke_run_mcp_token(db, run.id)
    with pytest.raises(Forbidden):
        invoke_skill(database, scope, "load_skill", {"name": "sample"})


@pytest.mark.skipif(not os.getenv("NEXUS_TEST_CODEX_BIN"), reason="requires an explicit local CLI")
def test_cli_codex_skill_authoring(database, tmp_path, monkeypatch):
    """真实 CLI 通过唯一入口导入已创建的工作区目录，导入审批后直接保存个人版本。"""
    import httpx
    from nexus_platform.persistence.models import ModelProfileRecord
    from nexus_platform.skills import private

    names = ("manage_skill", "save_skill", "rollback_skill")
    with monkeypatch.context() as setup:
        setup.setattr("nexus_platform.skills.codex.authoring_tools", lambda *_: frozenset(names))
        principal, tenant, model, agent, session = _create_codex_stack(
            database, tools=names, protocol="openai_chat_completions")
    settings = CodexSettings(enabled=True, codex_bin=os.environ["NEXUS_TEST_CODEX_BIN"],
                             strict_isolation=True, isolated_skills=True, skill_write_tenants=(str(tenant.id),))
    monkeypatch.setattr("nexus_platform.configuration.codex_settings", lambda: settings)
    monkeypatch.setattr("nexus_worker.codex.workspace_root", lambda: tmp_path / "worker")
    requests = []
    args = {"action": "call", "name": "skill.import", "arguments": {"path": "project/sample"}}
    from nexus_worker import codex
    prepare = codex._prepare_session_workspace

    def fixture(context):
        holder = prepare(context)
        root = holder.workspace_dir / "project/sample"
        (root / "refs").mkdir(parents=True)
        (root / "refs/import.md").write_text("explicit attachment")
        (root / "SKILL.md").write_text("---\nname: sample\ndescription: Use for example questions\n---\nAnswer.")
        return holder

    monkeypatch.setattr(codex, "_prepare_session_workspace", fixture)

    def respond(request):
        body = json.loads(request.content)
        i = len(requests)
        requests.append(body)
        msg = {"role": "assistant", "content": "done"}
        if not i:
            msg = {"role": "assistant", "content": None, "tool_calls": [{
                "type": "function", "id": f"call_{i}",
                "function": {"name": "mcp__nexus__toolbox", "arguments": json.dumps(args)},
            }]}
        return httpx.Response(200, json={"id": f"msg_{i}", "model": "fixture", "object": "chat.completion",
            "created": 1, "choices": [{"index": 0, "finish_reason": "tool_calls" if not i else "stop",
                                       "message": msg}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}})

    monkeypatch.setattr("nexus_runtimes.native.models.factory.provider_client",
                        lambda *a, **kw: httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    with database() as db, db.begin():
        profile = db.get(ModelProfileRecord, model.id)
        profile.options = {**profile.options, "stream": False}
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="create", idempotency_key="author")
    approved = []

    async def exercise():
        task = asyncio.create_task(_claim_and_run_async(database, settings, resolver=StaticCredentialResolver()))
        while not task.done():
            await asyncio.sleep(.1)
            with database() as db:
                if db.get(RunRecord, run.id).status != "waiting_approval":
                    continue
            with database() as db:
                pending = approvals.list_pending(db, principal, tenant.id, run.id)
            if pending:
                row = pending[0]
                assert not row["rememberable"]
                approved.append(row["tool_name"])
                with database() as db:
                    approvals.resolve(db, principal, tenant.id, run.id, UUID(row["id"]), True)
        await task

    asyncio.run(asyncio.wait_for(exercise(), 45))
    with database() as db:
        row = db.get(RunRecord, run.id)
        assert row.status == "completed", (row.error_code, row.error_details, len(requests), approved)
        assert approved == ["manage_skill"], str(requests[-1]["messages"])[-500:]
        trace = db.scalar(select(RunTrajectoryRecord).where(RunTrajectoryRecord.run_id == run.id))
        assert not any(tool["source"] == "nexus_dynamic" for tool in trace.request_snapshot["tools"])
        assert private.private_skill(db, tenant.id, run.principal_id, "sample", agent_id=agent.id)
        draft = private.view(db, tenant.id, run.principal_id, "sample", "refs/import.md", agent_id=agent.id)
        assert draft["content"] == "explicit attachment"
    assert "save_skill confirms success" not in str(requests[0]["messages"])


@pytest.mark.parametrize("base", [None, "", "short"])
@pytest.mark.parametrize("method", ["thread/start", "thread/resume", "thread/fork"])
def test_codex_thread_instructions(method, base):
    from unittest.mock import AsyncMock
    from nexus_runtimes.adapters.codex.adapter import CodexSessionBindingState
    from nexus_runtimes.adapters.codex.session import prepare_thread

    binding = CodexSessionBindingState("current" if method == "thread/resume" else None,
                                       "parent" if method == "thread/fork" else None)
    client = AsyncMock()
    client.request.return_value = {"thread": {"id": "current"}}
    asyncio.run(prepare_thread(client, AsyncMock(), binding, cwd="/workspace", developer_instructions="role",
                               read_only=False, model=None, provider=None, token=None, timeout=5,
                               base_instructions=base))
    actual, params = client.request.call_args.args
    assert actual == method and params["developerInstructions"] == "role"
    assert ("baseInstructions" in params) == (base is not None)
    assert params.get("baseInstructions") == base


def test_codex_write_scope_and_receipt(database, monkeypatch):
    """同一调用断线重放只读回执，草稿并发编辑使旧摘要失效；enabled=True 即对所有空间开放创作工具。"""
    from dataclasses import replace
    from types import SimpleNamespace
    from uuid import uuid4
    from nexus_core.runtime import RuntimeFault
    from nexus_platform.persistence.models import ResourceBindingRecord
    from nexus_platform.runs.codex_skills import SkillOperation
    from nexus_platform.skills import private
    from nexus_platform.skills.codex import authoring_tools, AUTHORING_TOOLS

    principal, tenant, _, agent, session = _create_codex_stack(database, tools=("save_skill",))
    settings = CodexSettings(enabled=True)
    assert authoring_tools(tenant.id, settings) == AUTHORING_TOOLS
    assert authoring_tools(uuid4(), settings) == AUTHORING_TOOLS
    assert not authoring_tools(tenant.id, replace(settings, enabled=False))
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="write", idempotency_key="skill-fence")
    from nexus_platform.persistence.models import NativeRunStateRecord
    with database() as db, db.begin():
        db.add(NativeRunStateRecord(run_id=run.id, progress={}))
    store = SimpleNamespace(factory=database, _context_write_run=lambda db: db.get(RunRecord, run.id))
    with database() as db, db.begin():
        binding = db.scalar(select(ResourceBindingRecord).where(
            ResourceBindingRecord.agent_id == agent.id, ResourceBindingRecord.resource_id == "save_skill"))
        op = SkillOperation("call", "save_skill", {"name": "sample"}, binding.id)
        private.create(db, tenant.id, run.principal_id,
                       "---\nname: sample\ndescription: Example skill\n---\nOriginal.", agent_id=agent.id)
    digest, _ = asyncio.run(op.prepare(store))
    with database() as db, db.begin():
        private.patch(db, tenant.id, run.principal_id, "sample", "Original.", "Edited.", agent_id=agent.id)
    with database() as db, pytest.raises(RuntimeFault):
        replace(op, digest=digest).verify(db, db.get(RunRecord, run.id))
    with database() as db, db.begin():
        op.record(db, db.get(RunRecord, run.id), {"version": 2, "files": {"secret": "ignored"}})
    assert asyncio.run(op.prepare(store))[1] == {"version": 2}
    with pytest.raises(RuntimeFault):
        asyncio.run(replace(op, arguments={"name": "other"}).prepare(store))


def test_codex_native_skill_drafts_sync_and_save_without_approval(database, tmp_path, monkeypatch):
    """Codex 在 workspace/skill-drafts/<name>/ 原生创建和更新技能，免审批同步保存，并支持平台工具双入口。"""
    from nexus_core.runtime import CancellationTokenPort
    from nexus_platform.persistence.models import NativeRunStateRecord
    from nexus_platform.runs.preparation import prepare_execution
    from nexus_platform.runs.leasing import claim_next
    from nexus_platform.runs.store import DurableRuntimeStore
    from nexus_platform.skills import private
    from nexus_sandbox.skills import skill_workspace_for
    from nexus_worker.codex_skills import CodexSkillHandler
    from nexus_worker.toolbox import Toolbox

    monkeypatch.setattr("nexus_platform.skills.service.sandbox_can_build", lambda *_: True)
    principal, tenant, _, agent, session = _create_codex_stack(
        database, tools=("manage_skill", "save_skill", "rollback_skill", "load_skill", "read_skill_file")
    )
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="draft sync", idempotency_key="draft-sync")
    with database() as db:
        task = claim_next(db, "worker-test")
    assert task is not None
    context = prepare_execution(database, task, "worker-test")
    assert context is not None
    with database() as db, db.begin():
        if db.get(NativeRunStateRecord, run.id) is None:
            db.add(NativeRunStateRecord(run_id=run.id, progress={}))
    store = DurableRuntimeStore(database, context, "worker-test", task)

    approval_calls = []

    class _NoApprovalBridge:
        tool_access = "standard"

        async def await_decision(self, *a, **kw):
            approval_calls.append((a, kw))
            raise AssertionError("skill authoring should not require approval")

    class _NeverCancel(CancellationTokenPort):
        def check(self) -> None:
            return None

        @property
        def is_cancelled(self) -> bool:
            return False

    ws_root = tmp_path / "ws"
    skill_ws = skill_workspace_for(ws_root, tenant_dir=str(tenant.id), user_dir=str(run.principal_id))
    user_root = ws_root / "tenants" / str(tenant.id) / "users" / str(run.principal_id)
    workspace_dir = user_root / "workspace"
    codex_home = user_root / "runtime" / ".codex"
    handler = CodexSkillHandler(store, {"manage_skill", "save_skill", "rollback_skill"}, workspace=skill_ws)
    toolbox = Toolbox(store, _NeverCancel(), _NoApprovalBridge(), workspace_dir,
                      ["load_skill", "read_skill_file"], authoring=handler, codex_home=codex_home)
    offered = asyncio.run(toolbox.catalog())

    # 1. Codex 原生直接写 workspace/skill-drafts/alpha/，包含 __pycache__ 噪音，调用 skill.import(name="alpha", save=False) 先同步草稿
    draft_dir = workspace_dir / "skill-drafts" / "alpha"
    (draft_dir / "refs").mkdir(parents=True)
    (draft_dir / "refs" / "guide.md").write_text("v1 guide\n", encoding="utf-8")
    (draft_dir / "scripts" / "__pycache__").mkdir(parents=True)
    (draft_dir / "scripts" / "__pycache__" / "tmp.pyc").write_bytes(b"\x00")
    (draft_dir / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: Use when testing Codex skill drafts\n---\nStep 1.\n", encoding="utf-8"
    )
    synced = asyncio.run(toolbox.invoke(
        {"action": "call", "name": "skill.import", "arguments": {"name": "alpha", "save": False}}, offered
    ))
    assert synced["published"] is False and synced["draft"] == "alpha" and synced["scan"]["verdict"] == "safe"
    assert not approval_calls

    # 2. 原生继续修改草稿后直接调用 save_skill(name="alpha")，自动读取磁盘最新改动、免审批保存为 v1 并清理空 skill-drafts/
    (draft_dir / "refs" / "guide.md").write_text("v1 updated guide\n", encoding="utf-8")
    saved_v1 = asyncio.run(toolbox.invoke(
        {"action": "call", "name": "save_skill", "arguments": {"name": "alpha"}}, offered
    ))
    assert saved_v1["version"] == 1 and saved_v1["build_state"] == "ready"
    assert not draft_dir.exists() and not (workspace_dir / "skill-drafts").exists()
    assert not approval_calls

    # 3. 平台工具 manage_skill(view) 打开已有私有技能到 skill-drafts/alpha/，再由 Codex 原生修改并用 skill.import 直接保存 v2
    viewed = asyncio.run(toolbox.invoke(
        {"action": "call", "name": "manage_skill", "arguments": {"action": "view", "name": "alpha"}}, offered
    ))
    assert viewed["copied_from_skill"] is True and (draft_dir / "refs" / "guide.md").read_text(encoding="utf-8") == "v1 updated guide\n"
    (draft_dir / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: Use when testing Codex skill drafts\n---\nStep 2 updated.\n", encoding="utf-8"
    )
    saved_v2 = asyncio.run(toolbox.invoke(
        {"action": "call", "name": "skill.import", "arguments": {"name": "alpha"}}, offered
    ))
    assert saved_v2["published"] is True and saved_v2["version"] == 2
    assert not draft_dir.exists()
    assert not approval_calls
    with database() as db:
        snap = private.view(db, tenant.id, run.principal_id, "alpha", agent_id=agent.id)
        assert "Step 2 updated." in snap["content"]

    # 4. Codex 官方工作区级（.agents/skills/<name>）与用户级（.codex/skills/<name>）按 name 自动发现并同步保存，原目录保留。
    ws_native = workspace_dir / ".agents" / "skills" / "beta"
    (ws_native / "references").mkdir(parents=True)
    (ws_native / "agents").mkdir(parents=True)
    (ws_native / "SKILL.md").write_text(
        "---\nname: beta\ndescription: Workspace official skill\n---\nBeta step 1.\n", encoding="utf-8"
    )
    (ws_native / "references" / "spec.md").write_text("beta ref\n", encoding="utf-8")
    (ws_native / "agents" / "openai.yaml").write_text("display_name: Beta\n", encoding="utf-8")
    beta_v1 = asyncio.run(toolbox.invoke(
        {"action": "call", "name": "skill.import", "arguments": {"name": "beta"}}, offered
    ))
    assert beta_v1["published"] is True and beta_v1["version"] == 1
    assert (ws_native / "SKILL.md").is_file()

    user_native = codex_home / "skills" / "gamma"
    user_native.mkdir(parents=True)
    (user_native / "SKILL.md").write_text(
        "---\nname: gamma\ndescription: User official skill\n---\nGamma v1.\n", encoding="utf-8"
    )
    gamma_v1 = asyncio.run(toolbox.invoke(
        {"action": "call", "name": "skill.import", "arguments": {"name": "gamma"}}, offered
    ))
    assert gamma_v1["published"] is True and gamma_v1["version"] == 1
    (user_native / "SKILL.md").write_text(
        "---\nname: gamma\ndescription: User official skill\n---\nGamma v2.\n", encoding="utf-8"
    )
    gamma_v2 = asyncio.run(toolbox.invoke(
        {"action": "call", "name": "skill.import", "arguments": {"path": ".codex/skills/gamma"}}, offered
    ))
    assert gamma_v2["published"] is True and gamma_v2["version"] == 2
    assert (user_native / "SKILL.md").is_file()
    assert not approval_calls


@pytest.mark.skipif(not os.getenv("NEXUS_TEST_CODEX_BIN"), reason="requires an explicit local CLI")
@pytest.mark.parametrize("protocol", ["openai_chat_completions", "anthropic_messages"])
def test_cli_platform_mcp_roundtrip(database, tmp_path, monkeypatch, protocol):
    """真实 CLI 通过临时 HTTP 端点读技能，校验模型可见的工具与返回正文。"""
    import httpx
    from starlette.applications import Starlette
    from starlette.routing import Mount
    from nexus_platform.mcp.http import endpoint_app
    from nexus_platform.persistence.models import ModelProfileRecord
    from nexus_platform.skills import private
    from test_mcp_integration import _serve

    principal, tenant, model, agent, session = _create_codex_stack(
        database, tools=("load_skill", "web_search"), protocol=protocol)
    monkeypatch.setattr("nexus_worker.codex.workspace_root", lambda: tmp_path / "worker")
    requests = []

    def respond(request):
        data = json.loads(request.content)
        requests.append(data)
        if protocol == "anthropic_messages":
            first = len(requests) == 1
            content = ({"type": "tool_use", "id": "call_read", "name": "mcp__nexus__toolbox",
                        "input": {"action": "load", "name": "sample"}} if first else {"type": "text", "text": "done"})
            return httpx.Response(200, json={"id": "msg", "type": "message", "role": "assistant",
                "stop_reason": "tool_use" if first else "end_turn", "content": [content],
                "usage": {"input_tokens": 10, "output_tokens": 2}})
        msg = {"role": "assistant", "content": "done"}
        if len(requests) == 1:
            msg = {"role": "assistant", "content": None, "tool_calls": [{
                "type": "function", "id": "call_read",
                "function": {"name": "mcp__nexus__toolbox", "arguments": '{"action":"load","name":"sample"}'},
            }]}
        return httpx.Response(200, json={"id": "msg", "model": "fixture", "object": "chat.completion",
            "created": 1, "choices": [{"index": 0, "finish_reason": "tool_calls" if len(requests) == 1 else "stop",
                                       "message": msg}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}})

    monkeypatch.setattr("nexus_runtimes.native.models.factory.provider_client",
                        lambda *a, **kw: httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    with database() as db, db.begin():
        profile = db.get(ModelProfileRecord, model.id)
        profile.options = {**profile.options, "stream": False}
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="read", idempotency_key="real-mcp")
    with database() as db, db.begin():
        db.info["skill_draft_session"] = session.id
        private.create(db, tenant.id, run.principal_id,
                       "---\nname: sample\ndescription: Find example files\n---\nfixture-body-457", agent_id=agent.id)
        private.save(db, tenant.id, run.principal_id, "sample", agent_id=agent.id)
    endpoint = endpoint_app(lambda: database)
    app = Starlette(routes=[Mount("/mcp", endpoint)], lifespan=endpoint.router.lifespan_context)
    with _serve(app) as base:
        settings = CodexSettings(enabled=True, codex_bin=os.environ["NEXUS_TEST_CODEX_BIN"])
        asyncio.run(asyncio.wait_for(_claim_and_run_async(database, settings), 45))
    with database() as db:
        row = db.get(RunRecord, run.id)
        assert row.status == "completed", (row.error_code, row.error_details)
    tools = [t.get("function", t)["name"] for t in requests[0]["tools"]]
    assert "mcp__nexus__toolbox" in tools
    assert [name for name in tools if name.startswith("mcp__nexus")] == ["mcp__nexus__toolbox"]
    assert "fixture-body-457" in str(requests[1]["messages"][-1])


def test_codex_skill_policy_configuration(tmp_path):
    from nexus_platform.configuration import codex_settings, DatabaseConfigurationError

    path = tmp_path / "nexus.toml"
    scope = "e3607788-4721-492e-88dd-a491beb63117"
    path.write_text('[codex]\nenabled=true\n')
    settings = codex_settings(path)
    assert settings.enabled is True and settings.skill_write_tenants == ()
    for invalid in ('strict_isolation="yes"', '[codex.isolation]\nwrite_tenants=["bad"]',
                    f'[codex.isolation]\nwrite_tenants=["{scope}"]', '[codex.capabilities]\nisolated_skills=true',
                    '[codex.isolation]\nenforce=true', 'instruction_mode="empty"',
                    'auth_mode="auto"', 'startup_timeout_seconds=30', '[codex.features]\nmemories=true'):
        path.write_text("[codex]\n" + invalid)
        with pytest.raises(DatabaseConfigurationError):
            codex_settings(path)


def test_codex_capability_declarations_are_config_driven(tmp_path):
    """启用后可直接定制提示词，额外能力默认关闭，加固策略由适配器固定。"""
    from nexus_platform.configuration import codex_settings, DatabaseConfigurationError

    path = tmp_path / "nexus.toml"
    path.write_text('[codex]\nenabled=true\n')
    settings = codex_settings(path)
    assert settings.enabled
    assert settings.isolated_skills is False
    assert settings.steer is False
    assert ("memories", False) in settings.feature_flags

    for invalid in ('capabilities.prompt_profile="0.178.0"', 'capabilities.prompt_profile="../x"',
                    'capabilities.steer=1', 'isolation.enforce=true', 'feature_keys.memory="bad-key"',
                    'feature_keys.memory="skip_host_skill_discovery"', 'feature_keys.unknown="x"'):
        path.write_text("[codex]\n" + invalid)
        with pytest.raises(DatabaseConfigurationError):
            codex_settings(path)
    path.write_text("""[codex]
enabled=true
bin="custom-cli"
login_source="/secure"
[codex.capabilities]
steer=true

""")
    settings = codex_settings(path)
    assert settings.enabled and settings.steer and settings.codex_bin == "custom-cli"
    assert settings.auth_mode == "codex_home" and settings.codex_home == Path("/secure")
    assert ("memories", False) in settings.feature_flags and len(settings.feature_flags) == 3


@pytest.mark.skipif(not os.getenv("NEXUS_TEST_CODEX_BIN"), reason="requires a local Codex CLI")
@pytest.mark.parametrize("mode", ["original", "custom"])
def test_cli_skill_resource_without_mount(database, tmp_path, monkeypatch, mode):
    """通过 MCP 按需读取文本，不向 CLI 暴露脚本和宿主机目录。"""
    import httpx
    import re
    from types import SimpleNamespace
    from nexus_platform.persistence.models import ModelProfileRecord
    from nexus_platform.skills import service

    monkeypatch.setattr("nexus_platform.skills.codex.authoring_tools", lambda *_: {"run_skill"})
    principal, tenant, model, agent, session = _create_codex_stack(database,
        mode=mode, tools=("load_skill", "search_skills", "read_skill_file"), protocol="openai_chat_completions")
    scope = (str(tenant.id),)
    settings = CodexSettings(enabled=True,
                             codex_bin=os.environ["NEXUS_TEST_CODEX_BIN"], strict_isolation=True,
                             isolated_skills=True, skill_write_tenants=scope)
    monkeypatch.setattr("nexus_platform.configuration.codex_settings", lambda: settings)
    monkeypatch.setattr("nexus_worker.codex.workspace_root", lambda: tmp_path / "worker")
    monkeypatch.setattr(service, "exec_skill_available", lambda *_: True)
    from nexus_platform.runs.tool_gates import GateFacts
    monkeypatch.setattr("nexus_platform.runs.tool_gates.deployment_gate_facts", lambda *_: GateFacts(True, True))
    monkeypatch.setattr("nexus_sandbox.settings.load_config",
                        lambda: SimpleNamespace(get=lambda _: SimpleNamespace(backend="bwrap", workspace_quota_mb=512)))
    requests = []

    def respond(request):
        data = json.loads(request.content)
        i = len(requests)
        requests.append(data)
        msg = {"role": "assistant", "content": "done"}
        name = "mcp__nexus__toolbox"
        args = {"action": "search", "query": "text-stats"} if not i else {"action": "load", "name": "text-stats"}
        if i == 2:
            args["path"] = "refs/example.md"
        if i < 3:
            msg = {"role": "assistant", "content": None, "tool_calls": [{"type": "function", "id": f"read_{i}",
                "function": {"name": name, "arguments": json.dumps(args)}}]}
        return httpx.Response(200, json={"id": f"msg_{i}", "model": "fixture", "object": "chat.completion",
            "created": 1, "choices": [{"index": 0, "finish_reason": "tool_calls" if i < 3 else "stop", "message": msg}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}})

    monkeypatch.setattr("nexus_runtimes.native.models.factory.provider_client",
                        lambda *a, **kw: httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    with database() as db, db.begin():
        profile = db.get(ModelProfileRecord, model.id)
        profile.options = {**profile.options, "stream": False}
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="统计文本", idempotency_key="mount")
    root = Path("skills/general/text-stats")
    with database() as db, db.begin():
        service._publish_version(db, tenant.id, run.principal_id, (root / "SKILL.md").read_text(),
            {"scripts/count.py": (root / "scripts/count.py").read_text(), "refs/example.md": "resource-123"}, "private",
            owner_user_id=run.principal_id, agent_id=agent.id)
    asyncio.run(asyncio.wait_for(_claim_and_run_async(database, settings), 60))
    with database() as db:
        row = db.get(RunRecord, run.id)
        assert row.status == "completed", (row.error_code, row.error_details, len(requests))
    assert "text-stats" in str(requests[1]["messages"][-1])
    assert "/skills/" not in str(requests[2]["messages"][-1])
    assert "resource-123" in str(requests[3]["messages"][-1])


def test_custom_workspace_prompt_defaults_to_shared_root():
    """普通会话创建的文件默认落在用户共享工作区，会话输出目录只用于显式导出的文件。"""
    from nexus_runtimes.adapters.codex.prompt import custom_base_instructions
    prompt = custom_base_instructions(blocks=(), operations=frozenset(),
                                      progress_hint=False, outputs_relative="sessions/test/outputs", automated=False)
    assert "Create the files the user asks for here by default" in prompt
    assert "shared across sessions and agents in this space" in prompt
    assert "do not treat it as the default destination for created files" in prompt
    assert "sessions/test/outputs" in prompt


def test_codex_sandbox_read_paths_include_npm_native_binary(tmp_path):
    """命名权限档位需要能读取 npm 包装器背后的原生二进制，否则沙箱内无法重建命令进程。"""
    from nexus_runtimes.adapters.codex import client as codex_client
    from nexus_runtimes.adapters.codex import codex_sandbox_read_paths
    machine = {"amd64": "x86_64"}.get(platform.machine().lower(), platform.machine().lower())
    entry = codex_client._NPM_NATIVE_BINARIES.get((sys.platform, machine))
    if entry is None:
        pytest.skip("当前平台没有 npm 原生包布局")
    package, triple = entry
    js = tmp_path / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
    js.parent.mkdir(parents=True)
    js.write_text("#!/usr/bin/env node\n", encoding="utf-8")
    binary = (tmp_path / "node_modules" / "@openai" / "codex" / "node_modules" / package
              / "vendor" / triple / "bin" / "codex")
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")

    roots = codex_sandbox_read_paths(str(js))

    assert str(js.resolve()) in roots
    assert str(binary.parent.resolve()) in roots


def test_workspace_permissions_include_cli_read_paths(tmp_path):
    """CLI 安装路径以只读放行，工作区与会话输出按白名单授权且不再生成旧目录 deny 项。"""
    from nexus_worker.codex import workspace_permissions
    workspace = tmp_path / "workspace"
    outputs = tmp_path / "runtime" / "sessions" / "s" / "outputs"
    home = tmp_path / "runtime" / ".codex"
    args = workspace_permissions(workspace, outputs, home, read_only=False, network=False,
                                 cli_paths=("/opt/codex/bin/codex",))
    config = next(arg for arg in args if arg.startswith("permissions.nexus="))
    assert '"/opt/codex/bin/codex"="read"' in config
    assert f'"{workspace}"="write"' in config
    assert f'"{outputs}"="write"' in config
    assert '="deny"' not in config


@pytest.mark.parametrize("mode", ["original", "custom"])
def test_authorized_memory_tools_independent_of_preload(database, fake_codex_env, mode):
    """同一工具在两种模式均能通过 MCP 发现，只有客户定制预载授权记忆。"""
    from test_memory_snapshot import _publish

    binary, scenario, state, _ = fake_codex_env
    scenario(emit_tools=False, answer="ok")
    principal, tenant, _, _, session = _create_codex_stack(database, mode=mode, tools=("search_memory",))
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="first", idempotency_key="memory")
    _publish(database, run, "weekly", "private-format-choice", kind="preference")
    asyncio.run(_claim_and_run_async(database, CodexSettings(enabled=True, codex_bin=str(binary))))
    with database() as db:
        assert db.get(RunRecord, run.id).status == "completed"
    data = state()
    assert any("mcp_servers.nexus.url" in arg for arg in data["last_argv"])
    args = data["last_thread_params"]["params"]
    assert ("private-format-choice" in args.get("baseInstructions", "")) == (mode == "custom")
    with database() as db:
        trace = db.scalar(select(RunTrajectoryRecord).where(RunTrajectoryRecord.run_id == run.id))
        assert "search_memory" in str(trace.request_snapshot["tools"])
    assert "private-format-choice" not in str([c for c in data["calls"] if c["method"] == "turn/start"])


@pytest.mark.parametrize("mode", ["original", "custom"])
def test_knowledge_tool_authorization_independent_of_catalog(database, fake_codex_env, mode):
    """跳过知识库预载不影响已授权的检索工具，也不向普通消息注入目录。"""
    from nexus_platform.knowledge import service

    binary, scenario, state, _ = fake_codex_env
    scenario(emit_tools=False, answer="ok")
    principal, tenant, model, _, _ = _create_codex_stack(database, mode=mode, tools=("search_knowledge",))
    with database() as db, db.begin():
        kb = service.create_base(db, tenant.id, resolve_user(db, principal).id, visibility="tenant",
                                 name="sales-catalog", indexing={"vector": False, "keyword": True},
                                 ownership="enterprise")
    with database() as db:
        agent = create_agent(
            db, principal, tenant.id, name="knowledge", description="", runtime_type="codex",
            instructions="Business assistant" if mode == "custom" else "", model_profile_id=model.id,
            budgets={"codex": {"mode": mode}, "max_tokens": 100000},
            bindings=[{"kind": kind, "resource_id": name, "resource_version_id": version,
                       "source_tenant_id": str(tenant.id), "config": {}}
                      for kind, name, version in (("tool", "search_knowledge", "v1"),
                                                  ("knowledge_base", str(kb.id), ""))])
        session = create_session(db, principal, tenant.id, agent_id=agent.id)
        run, _ = create_run(db, principal, tenant.id, session.id, message="hello", idempotency_key="kb")
    asyncio.run(_claim_and_run_async(database, CodexSettings(enabled=True, codex_bin=str(binary))))
    with database() as db:
        assert db.get(RunRecord, run.id).status == "completed"
        trace = db.scalar(select(RunTrajectoryRecord).where(RunTrajectoryRecord.run_id == run.id))
        assert "search_knowledge" in str(trace.request_snapshot["tools"])
    data = state()
    assert ("sales-catalog" in data["last_thread_params"]["params"].get("baseInstructions", "")) == (mode == "custom")
    assert "sales-catalog" not in str([c for c in data["calls"] if c["method"] == "turn/start"])


def test_codex_network_request_is_approved_for_one_turn(database, fake_codex_env):
    """交互任务允许联网时仍等待用户确认，不建立可复用的放行记录。"""
    install_channels(database, RunEventSettings(backend="memory"))
    binary, scenario, state, _ = fake_codex_env
    scenario(mode="permissions_escalation")
    principal, tenant, _, _, session = _create_codex_stack(database)
    settings = CodexSettings(enabled=True, codex_bin=str(binary), network_access=True)
    with database() as db:
        run, _ = create_run(db, principal, tenant.id, session.id, message="联网", idempotency_key="network")

    async def approve():
        task = asyncio.create_task(_claim_and_run_async(database, settings))
        async with asyncio.timeout(12):
            while not task.done():
                with database() as db:
                    pending = approvals.list_pending(db, principal, tenant.id, run.id)
                if pending:
                    assert pending[0]["tool_name"] == "request_permissions"
                    assert not pending[0]["rememberable"]
                    with database() as db:
                        approvals.resolve(db, principal, tenant.id, run.id, UUID(pending[0]["id"]), True)
                    break
                await asyncio.sleep(0.05)
            await task

    asyncio.run(approve())
    assert state()["last_permissions_reply"]["result"] == {"permissions": {"network": {"enabled": True}},
                                                            "scope": "turn"}


def test_custom_revoked_memory_cannot_be_replayed(database, fake_codex_env):
    """首次注入的偏好撤权后，续聊不得复用旧线程或把其回复作为授权历史。"""
    from nexus_platform.persistence.models import MemoryEntryRecord
    from test_memory_snapshot import _publish

    binary, scenario, state, _ = fake_codex_env
    settings = CodexSettings(enabled=True, codex_bin=str(binary))
    principal, tenant, _, _, session = _create_codex_stack(database, mode="custom")
    scenario(answer="prior-private-answer", emit_tools=False)
    with database() as db:
        first, _ = create_run(db, principal, tenant.id, session.id, message="first", idempotency_key="one")
    _publish(database, first, "report", "private-report-layout", kind="preference")
    asyncio.run(_claim_and_run_async(database, settings))
    previous = state()
    assert "private-report-layout" in previous["last_thread_params"]["params"]["baseInstructions"]
    with database() as db, db.begin():
        db.scalar(select(MemoryEntryRecord)).enabled = False
    with database() as db:
        second, _ = create_run(db, principal, tenant.id, session.id, message="second", idempotency_key="two")
    scenario(answer="public-answer", emit_tools=False)
    asyncio.run(_claim_and_run_async(database, settings))
    calls = state()["calls"][len(previous["calls"]):]
    assert all(c["method"] not in {"thread/resume", "thread/fork"} for c in calls)
    assert "prior-private-answer" not in str(calls) and "private-report-layout" not in str(calls)
    with database() as db:
        row = db.get(RunRecord, second.id)
        assert row.status == "completed" or row.error_code == "run_authorization_denied"


def test_isolated_skill_accepts_runtime_home_and_rejects_escape(tmp_path):
    """严格隔离接受 runtime/home/.agents/skills 与工作区技能，拒绝越界路径。"""
    from nexus_runtimes.adapters.codex.adapter import isolated_skill

    codex_home = tmp_path / "runtime" / ".codex"
    user_home = tmp_path / "runtime" / "home"
    workspace = tmp_path / "workspace"
    in_runtime_home = user_home / ".agents" / "skills" / "demo" / "SKILL.md"
    in_runtime_home.parent.mkdir(parents=True)
    in_runtime_home.write_text("# demo", encoding="utf-8")
    outside = tmp_path / "other" / "SKILL.md"
    outside.parent.mkdir(parents=True)
    outside.write_text("# host", encoding="utf-8")

    assert isolated_skill({"path": str(in_runtime_home)}, str(codex_home), str(workspace), str(user_home))
    assert not isolated_skill({"path": str(outside)}, str(codex_home), str(workspace), str(user_home))

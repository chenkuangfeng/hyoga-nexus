"""真实 Codex stdio 契约。显式选择 CLI 与环回模型，在线测试须显式启用。"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import perf_counter

import pytest

from nexus_runtimes.adapters.codex.client import (
    AsyncCodexAppServerClient, CodexAppServerError, build_clean_env, resolve_codex_command,
)
from nexus_runtimes.adapters.codex.probe import probe_codex_cli_sync
from nexus_runtimes.adapters.codex.usage import CodexUsageTracker


@pytest.fixture
def cli(tmp_path):
    """隔离认证和工作目录。显式指定无效二进制时应失败。"""
    binary = os.getenv("NEXUS_TEST_CODEX_BIN")
    if not binary:
        pytest.skip("设置 NEXUS_TEST_CODEX_BIN 后启用真实 CLI")
    binary = shutil.which(binary)
    assert binary, "指定的 Codex CLI 不可用"
    home = tmp_path / "home"
    work = tmp_path / "work"
    home.mkdir()
    work.mkdir()
    return binary, home, work


def test_cli_schema(cli):
    """校验协议入口与用量字段。声明可见不代表在线能力已验证。"""
    binary, home, work = cli
    subprocess.run(
        [*resolve_codex_command(binary), "app-server", "generate-json-schema", "--out", str(work)],
        env=build_clean_env(codex_home=str(home)), cwd=work, check=True, timeout=30,
    )
    for name, methods in {
        "ClientRequest": ("thread/start", "thread/resume", "thread/fork", "turn/start", "turn/steer"),
        "ServerRequest": ("item/tool/requestUserInput", "item/commandExecution/requestApproval"),
        "ServerNotification": ("thread/tokenUsage/updated", "thread/compacted", "turn/completed"),
    }.items():
        schema = json.loads((work / f"{name}.json").read_text("utf-8"))
        declared = {method for item in schema["oneOf"]
                    for method in item["properties"]["method"]["enum"]}
        assert set(methods) <= declared
    usage = json.loads((work / "v2/ThreadTokenUsageUpdatedNotification.json").read_text("utf-8"))
    assert {"last", "total"} <= set(usage["definitions"]["ThreadTokenUsage"]["required"])


class _Responses(BaseHTTPRequestHandler):
    """仅返回合成文本和已知用量，不记录模型请求、路径或头部。"""

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if hasattr(self.server, "prompt_checks"):
            self.server.prompt_checks.append((
                b"Write clean code inside the workspace." in body,
                b"<environment_context>" in body, b"Filesystem sandboxing" in body,
                b"Reference data only." in body,
            ))
        if hasattr(self.server, "instruction_checks"):
            data = json.loads(body)
            developer = [item for item in data["input"] if item.get("role") == "developer"]
            self.server.instruction_checks.append((
                b"base-fixture-45" in body, b"role-fixture-45" in body,
                len(str(data.get("instructions", ""))) + sum(len(str(item)) for item in developer),
            ))
        interaction = getattr(self.server, "interaction", None)
        if interaction and b"confirmed-value-732" in body:
            self.server.received.set()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        # 常规测试只调用未注册的合成工具。只读探针单独启用 CLI 的工作区命令。
        if self.server.first_request:
            self.server.first_request = False
            item = {"type": "function_call", "name": "fixture_only", "call_id": "call_fixture",
                    "id": "fc_fixture", "arguments": "{}"}
            if getattr(self.server, "write_probe", False):
                # 只针对 pytest 独立目录内的两个探针，不触碰真实工作区。
                command = "printf probe-start; printf x > ./probe.txt; printf x > ../outputs/probe.txt"
                item.update(name="exec_command", arguments=json.dumps({"cmd": command}))
            if interaction == "question":
                item.update(name="request_user_input", arguments=json.dumps({"questions": [{
                    "id": "choice", "header": "Mode", "question": "Which mode?",
                    "options": [{"label": "A", "description": "First"}, {"label": "B", "description": "Second"}],
                }]}))
            if interaction == "steer":
                self.server.started.set()
                if not self.server.resume.wait(15):
                    return
            self.send_event("response.created", response={"id": "resp_tool"})
            self.send_event("response.output_item.done", item=item, output_index=0)
            self.send_event("response.completed", response={
                "id": "resp_tool", "status": "completed", "output": [item],
                "usage": {"input_tokens": 50, "output_tokens": 5, "total_tokens": 55},
            })
            return
        item = {"id": "msg_1", "type": "message", "role": "assistant", "content": []}
        self.send_event("response.created", response={"id": "resp_1"})
        self.send_event("response.output_item.added", item=item, output_index=0)
        chunk = "OK" * 256
        for _ in range(128):
            self.send_event("response.output_text.delta", item_id="msg_1", delta=chunk,
                            output_index=0, content_index=0)
        item["content"] = [{"type": "output_text", "text": chunk * 128}]
        self.send_event("response.output_item.done", item=item, output_index=0)
        self.send_event("response.completed", response={
            "id": "resp_1", "status": "completed", "output": [item],
            "usage": {"input_tokens": 100, "output_tokens": 5, "total_tokens": 105},
        })

    def send_event(self, kind, **fields):
        payload = json.dumps({"type": kind, **fields})
        self.wfile.write(f"event: {kind}\ndata: {payload}\n\n".encode())


async def _measure(cli, *, endpoint=None, key=None, rounds=2, write_probe=False, instruction_check=False, base=None):
    """跨进程连续执行，输出阶段耗时和计量数字，不保存原始事件。"""
    binary, home, work = cli
    start = perf_counter()
    probe = probe_codex_cli_sync(binary)
    assert probe.version_supported, probe.reason
    print("version", probe.version, "probe_ms", round((perf_counter() - start) * 1000))
    args = ["-c", 'sandbox_mode="read-only"', "-c", 'approval_policy="never"']
    if endpoint:
        for setting in ('model_provider="fixture"', 'model_providers.fixture.name="fixture"',
                        'model_providers.fixture.wire_api="responses"',
                        f'model_providers.fixture.base_url="{endpoint}"'):
            args.extend(["-c", setting])
    thread = None
    for index in range(rounds):
        method = "thread/resume" if index else "thread/start"
        if instruction_check and index == 2:
            method = "thread/fork"
        client = AsyncCodexAppServerClient(
            codex_bin=binary, codex_home=str(home), cwd=str(work), extra_args=args,
            extra_env={"OPENAI_API_KEY": key} if key else {},
            redact_secrets=(key,) if key else (),
        )
        timings = {}
        start = perf_counter()

        def mark(name):
            timings[name] = round((perf_counter() - start) * 1000, 1)

        try:
            async with asyncio.timeout(60):
                await client.start()
                mark("spawn")
                await client.initialize()
                mark("initialized")
                params = {"cwd": str(work), "sandbox": "read-only", "approvalPolicy": "never"}
                if instruction_check:
                    params["developerInstructions"] = "role-fixture-45"
                    if base is not None:
                        params["baseInstructions"] = base
                if write_probe:
                    params["model"] = "gpt-5.4"
                if thread:
                    params["threadId"] = thread
                result = await client.request(method, params)
                mark(method)
                assert result["sandbox"]["type"] == "readOnly"
                assert not result["sandbox"].get("networkAccess")
                assert result["approvalPolicy"] == "never"
                if thread:
                    assert (result["thread"]["id"] == thread) == (method == "thread/resume")
                thread = result["thread"]["id"]
                turn = await client.request("turn/start", {
                    "threadId": thread, "input": [{"type": "text", "text": "Reply only OK. Do not use tools."}],
                })
                tracker = CodexUsageTracker(resumed=method == "thread/resume")
                usage = []
                commands = []
                text_size = 0
                max_depth = 0
                while True:
                    # 仅在基准测试中读取客户端内部队列，记录消费点采样值。
                    max_depth = max(max_depth, client._events.qsize())
                    event = await client.next_event()
                    if event is None:
                        continue
                    assert event.kind == "notification", event.kind
                    name = event.payload["method"]
                    data = event.payload.get("params", {})
                    if data.get("threadId") != thread:
                        continue
                    if name == "item/completed" and data.get("item", {}).get("type") == "commandExecution":
                        commands.append(data["item"])
                    if name == "item/agentMessage/delta":
                        text_size += len(data["delta"])
                        if "first_text" not in timings:
                            mark("first_text")
                    if name == "thread/tokenUsage/updated":
                        if data["turnId"] == turn["turn"]["id"]:
                            tracker.update(data)
                        else:
                            tracker.seed(data)
                        counts = data["tokenUsage"]
                        usage.append((counts["last"]["totalTokens"], counts["total"]["totalTokens"]))
                    if name == "turn/completed" and data["turn"]["id"] == turn["turn"]["id"]:
                        mark("completed")
                        assert data["turn"]["status"] == "completed", data["turn"]["status"]
                        break
                # Linux 下只报告直接子进程的高水位，包装进程不代表完整进程树。
                status = Path(f"/proc/{client._proc.pid}/status")
                rss = None
                if status.exists():
                    rss = next((int(row.split()[1]) for row in status.read_text().splitlines()
                                if row.startswith("VmHWM:")), None)
                print("elapsed_ms", timings, "last_total", usage, "queue_sample", max_depth, "child_peak_kib", rss)
                assert "first_text" in timings and usage
                if write_probe:
                    assert len(commands) == 1
                    result = commands[0]
                    assert result["status"] == "failed", result
                    assert not (work / "probe.txt").exists()
                    assert not (work.parent / "outputs" / "probe.txt").exists()
                    output = result.get("aggregatedOutput", "")
                    assert "probe-start" in output and output.count("probe.txt") >= 2, result
                if endpoint and not instruction_check:
                    assert text_size == 65536
                    expected = 160 + 105 * index
                    assert usage[-1] == (105, expected)
                    assert not tracker.incomplete
                    assert tracker.usage["total_tokens"] == (160 if method == "thread/start" else 105)
                    if method == "thread/start":
                        assert (55, 55) in usage
        finally:
            await client.close()


@pytest.mark.parametrize("write_probe", [False, True], ids=["resume", "read_only"])
def test_cli_local_turns(cli, write_probe):
    """使用真正的 app-server 和本地 Responses 流，跨进程恢复同一线程。"""
    with ThreadingHTTPServer(("127.0.0.1", 0), _Responses) as server:
        server.first_request = True
        server.write_probe = write_probe
        if write_probe:
            (cli[2].parent / "outputs").mkdir()
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            asyncio.run(_measure(cli, endpoint=f"http://127.0.0.1:{server.server_port}/v1",
                                 rounds=1 if write_probe else 20, write_probe=write_probe))
        finally:
            server.shutdown()
            worker.join()


@pytest.mark.skipif(os.getenv("NEXUS_TEST_CODEX_ONLINE") != "1", reason="在线测试需要显式启用")
def test_cli_online_turns(cli):
    """使用专用测试凭据发起两次真实请求，可能产生费用。"""
    key = os.environ["NEXUS_TEST_CODEX_KEY"]
    if not key.strip():
        pytest.fail("缺少专用在线测试密钥")
    asyncio.run(_measure(cli, key=key))


async def _interaction(cli, server):
    """验证反向追问或有 Turn 前置条件的补充指令确实进入下一次模型请求。"""
    binary, home, work = cli
    endpoint = f"http://127.0.0.1:{server.server_port}/v1"
    args = []
    for option in ('model_provider="fixture"', 'model_providers.fixture.name="fixture"',
                   'model_providers.fixture.wire_api="responses"', f'model_providers.fixture.base_url="{endpoint}"',
                   'sandbox_mode="read-only"', 'approval_policy="never"'):
        args.extend(["-c", option])
    if server.interaction == "question":
        args.extend(["-c", "features.default_mode_request_user_input=true"])
    client = AsyncCodexAppServerClient(codex_bin=binary, codex_home=str(home), cwd=str(work), extra_args=args)
    try:
        async with asyncio.timeout(45):
            await client.start()
            await client.initialize()
            thread = await client.request("thread/start", {
                "cwd": str(work), "model": "gpt-5.4", "sandbox": "read-only", "approvalPolicy": "never",
            })
            tid = thread["thread"]["id"]
            turn = await client.request("turn/start", {"threadId": tid, "input": [{"type": "text", "text": "test"}]})
            active = turn["turn"]["id"]
            if server.interaction == "steer":
                assert await asyncio.to_thread(server.started.wait, 12)
                correction = {"threadId": tid, "expectedTurnId": active,
                              "input": [{"type": "text", "text": "confirmed-value-732"}]}
                with pytest.raises(CodexAppServerError):
                    await client.request("turn/steer", {**correction, "expectedTurnId": "expired"})
                ack = await client.request("turn/steer", correction)
                assert ack["turnId"] == active
                server.resume.set()
            replies = 0
            while True:
                event = await client.next_event()
                if event is None:
                    continue
                assert event.kind != "eof"
                msg = event.payload
                params = msg.get("params", {})
                if event.kind == "server_request":
                    assert server.interaction == "question" and msg["method"] == "item/tool/requestUserInput"
                    assert params["threadId"] == tid and params["turnId"] == active
                    assert params["questions"][0]["id"] == "choice"
                    await client.respond(msg["id"], {"answers": {"choice": {"answers": ["confirmed-value-732"]}}})
                    replies += 1
                elif msg.get("method") == "turn/completed" and params["turn"]["id"] == active:
                    assert params["turn"]["status"] == "completed"
                    break
            assert replies == int(server.interaction == "question")
            assert server.received.is_set()
            if server.interaction == "steer":
                with pytest.raises(CodexAppServerError):
                    await client.request("turn/steer", correction)
    finally:
        server.resume.set()
        await client.close()


@pytest.mark.parametrize("interaction", ["steer", "question"])
def test_cli_interaction(cli, interaction):
    """分开验证两种交互能力，禁止仅根据 Schema 声明启用运行时功能。"""
    with ThreadingHTTPServer(("127.0.0.1", 0), _Responses) as server:
        server.first_request = True
        server.interaction = interaction
        server.started, server.resume, server.received = (threading.Event() for _ in range(3))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            asyncio.run(_interaction(cli, server))
        finally:
            server.shutdown()
            worker.join()


def test_cli_instruction_modes(cli):
    """三种基础指令经真实 start、resume、fork 到达本地 Responses，开发者角色始终保留。"""
    sizes = []
    for index, base in enumerate((None, "base-fixture-45", "")):
        home = cli[1] / str(index)
        home.mkdir()
        with ThreadingHTTPServer(("127.0.0.1", 0), _Responses) as server:
            server.first_request = True
            server.instruction_checks = []
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                asyncio.run(_measure((cli[0], home, cli[2]), endpoint=f"http://127.0.0.1:{server.server_port}/v1",
                                     rounds=3, instruction_check=True, base=base))
            finally:
                server.shutdown()
                worker.join()
            assert len(server.instruction_checks) == 4
            assert all(marker == bool(base) and role for marker, role, _ in server.instruction_checks)
            sizes.append([size for _, _, size in server.instruction_checks])
    assert all(default > short > empty for default, short, empty in zip(*sizes))

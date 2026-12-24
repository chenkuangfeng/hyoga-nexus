"""本机模型转换的权限、流式输出、资源清理与历史映射。"""
import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from nexus_core.runtime import ModelChunk, RuntimeFault, ToolCall
from nexus_runtimes.adapters.codex.bridge import ModelBridge, translate


def test_custom_tool_history_and_limit():
    request, custom = translate({"instructions": "rules", "input": [
        {"role": "developer", "content": "task"},
        {"type": "custom_tool_call", "name": "apply_patch", "call_id": "id", "input": "patch"},
        {"type": "custom_tool_call_output", "call_id": "id", "output": "ok"},
    ], "tools": [{"type": "custom", "name": "apply_patch"}]}, 512)
    assert custom == {"apply_patch"}
    assert request.max_output_tokens == 512
    assert [m.role for m in request.messages] == ["system", "system", "assistant", "tool"]
    assert json.loads(request.messages[-2].tool_calls[0].arguments) == {"input": "patch"}
    assert request.messages[-1].tool_call_id == "id"
    multi, _ = translate({"input": [{"role": "user", "content": [
        {"type": "input_text", "text": "Part 1"},
        {"type": "input_text", "text": "Part 2"},
    ]}]}, 512)
    assert multi.messages[0].content == "Part 1\n\nPart 2"
    with pytest.raises(ValueError):
        translate({"input": [{"role": "user", "content": [{"type": "input_image"}]}]}, 512)


@pytest.mark.parametrize("mode", ["ok", "cancel", "error"])
def test_isolated_bridge(mode):
    async def exercise():
        finished = asyncio.Event()
        authorize = AsyncMock()

        class Model:
            close = AsyncMock()

            async def stream(self, request):
                try:
                    yield ModelChunk("reasoning", text="summary")
                    if mode == "cancel":
                        await asyncio.Event().wait()
                    if mode == "error":
                        raise RuntimeFault("model_rate_limited")
                    yield ModelChunk("text", text="answer")
                    yield ModelChunk("tool_call", tool_call=ToolCall("id", "patch", '{"input":"diff"}'))
                    yield ModelChunk("usage", input_tokens_total=10, total_tokens=13,
                                     usage={"output": 3, "cache_read": 4})
                    yield ModelChunk("done", finish_reason="tool_calls")
                finally:
                    finished.set()

        store = AsyncMock()
        store.start_trajectory_record.return_value = "trace"
        bridge = ModelBridge(Model(), 512, authorize, store=store, base_tokens=7)
        body = {"input": [{"role": "user", "content": "test"}], "tools": [{"type": "custom", "name": "patch"}]}
        async with httpx.AsyncClient(trust_env=False) as client:
            async with bridge.serve() as url:
                target = url + "/responses"
                assert (await client.post(target, json=body, headers={"Authorization":"Bearer wrong"})).status_code == 401
                authorize.assert_not_called()
                headers = {"Authorization": "Bearer " + bridge.key}
                async with client.stream("POST", target, json=body, headers=headers) as reply:
                    events = []
                    async for line in reply.aiter_lines():
                        if line.startswith("data: "):
                            events.append(json.loads(line[6:]))
                            if mode == "cancel" and events[-1]["type"].endswith("delta"):
                                break
                await asyncio.wait_for(finished.wait(), 2)
                authorize.assert_awaited_once()
                if mode == "ok":
                    assert events[-1]["response"]["output"][-1]["input"] == "diff"
                    assert any(e.get("delta") == "answer" for e in events)
                if mode == "error":
                    assert bridge.failure == "model_rate_limited"
                    assert events[-1]["type"] == "response.failed"
                if mode == "ok":
                    body["input"].extend([
                        {"type": "custom_tool_call", "name": "patch", "call_id": "id", "input": "diff"},
                        {"type": "custom_tool_call_output", "call_id": "id", "output": "ok"},
                    ])
                    assert (await client.post(target, json=body, headers=headers)).status_code == 200
            starts = store.start_trajectory_record.await_args_list
            ends = store.finish_trajectory_record.await_args_list
            assert len(starts) == len(ends) == bridge.recorded_calls == (2 if mode == "ok" else 1)
            assert starts[0].args[3]["tools"][0]["custom"]
            assert ends[0].kwargs["response_snapshot"]["reasoning"] == "summary"
            if mode == "ok":
                assert starts[1].args[:2] == (1, 2)
                assert starts[1].args[3]["messages"][-1]["tool_call_id"] == "id"
                assert [e.kwargs["run_total_tokens"] for e in ends] == [20, 33]
                assert ends[0].kwargs["usage"]["cached_tokens"] == 4
                snapshot = ends[0].kwargs["response_snapshot"]
                assert snapshot["text"] == "answer"
                assert snapshot["tool_calls"][0]["id"] == "id"
            else:
                assert ends[0].kwargs["status"] == "failed"
                assert ends[0].kwargs["error_code"] == ("cancelled" if mode == "cancel" else "model_rate_limited")
            bridge.model.close.assert_awaited_once()
            with pytest.raises(httpx.ConnectError):
                await client.post(target, json=body, headers=headers)

    asyncio.run(exercise())


@pytest.mark.parametrize("external_count", [None, 0, 2])
def test_codex_adapter_emits_standard_text_events_across_tool_steps(tmp_path, external_count):
    """Codex 流式与定稿事件必须使用统一的 text 字段并按阶段性回复推进分段 turn。"""
    from nexus_core.runtime import ExecutionBudget, ModelMessage, RunContext, RunRequest, RuntimeProgress
    from nexus_runtimes.adapters.codex.adapter import CodexRuntimeAdapter, CodexSessionBindingState
    from nexus_runtimes.adapters.codex.client import AppServerWireEvent

    class Token:
        def check(self):
            pass

        async def wait(self):
            await asyncio.Event().wait()

    emitted: list[tuple[str, dict]] = []
    messages: list[tuple[str, str]] = []

    class Store:
        async def claim_codex_steer(self):
            return None

        async def resolve_codex_steer(self, directive_id, accepted):
            pass

        async def emit(self, kind, payload):
            emitted.append((kind, dict(payload)))

        async def message(self, msg):
            messages.append((msg.role, msg.content))
            return None

        async def save_progress(self, progress):
            pass

        async def start(self, call, binding_id):
            emitted.append(("tool.started", {"invocation_id": "inv_1", "name": call.name}))
            return "inv_1"

        async def tool_progress(self, invocation_id, text):
            pass

        async def finish_tool(self, invocation_id, status, summary, error_code):
            emitted.append(("tool.completed", {"invocation_id": invocation_id, "summary": summary}))

    class Binding:
        async def load(self):
            return CodexSessionBindingState()

        async def save(self, thread_id, *, forked_from=None):
            pass

        async def confirm(self):
            pass

    class ApprovalBridge:
        tool_access = "standard"

    wire = iter([
        AppServerWireEvent("notification", {"method": "turn/started", "params": {"threadId": "t1", "turn": {"id": "u1"}}}),
        AppServerWireEvent("notification", {"method": "item/reasoning/summaryTextDelta", "params": {"threadId": "t1", "turnId": "u1", "delta": "分析中"}}),
        AppServerWireEvent("notification", {"method": "item/completed", "params": {"threadId": "t1", "turnId": "u1", "item": {"id": "r1", "type": "reasoning", "summary": [{"type": "summary_text", "text": "分析中"}]}}}),
        AppServerWireEvent("notification", {"method": "item/agentMessage/delta", "params": {"threadId": "t1", "turnId": "u1", "delta": "我先检查目录。"}}),
        AppServerWireEvent("notification", {"method": "item/completed", "params": {"threadId": "t1", "turnId": "u1", "item": {"id": "m1", "type": "agentMessage", "text": "我先检查目录。"}}}),
        AppServerWireEvent("notification", {"method": "item/started", "params": {"threadId": "t1", "turnId": "u1", "item": {"id": "c1", "type": "commandExecution", "command": "ls", "cwd": str(tmp_path)}}}),
        AppServerWireEvent("notification", {"method": "item/completed", "params": {"threadId": "t1", "turnId": "u1", "item": {"id": "c1", "type": "commandExecution", "command": "ls", "cwd": str(tmp_path), "exitCode": 0, "aggregatedOutput": "ok\n"}}}),
        AppServerWireEvent("notification", {"method": "item/agentMessage/delta", "params": {"threadId": "t1", "turnId": "u1", "delta": "目录正常。"}}),
        AppServerWireEvent("notification", {"method": "item/completed", "params": {"threadId": "t1", "turnId": "u1", "item": {"id": "m2", "type": "agentMessage", "text": "目录正常。"}}}),
        AppServerWireEvent("notification", {"method": "thread/tokenUsage/updated", "params": {"threadId": "t1", "turnId": "u1", "tokenUsage": {"last": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15}}}}),
        AppServerWireEvent("notification", {"method": "turn/completed", "params": {"threadId": "t1", "turn": {"id": "u1", "status": "completed"}}}),
    ])

    class FakeClient:
        buffer_overflowed = False

        async def start(self):
            pass

        async def initialize(self, **kwargs):
            return {}

        async def request(self, method, params, **kwargs):
            if method == "thread/start":
                return {"thread": {"id": "t1"}}
            if method == "turn/start":
                if external_count == 0:
                    raise RuntimeFault("model_request_rejected")
                return {"turn": {"id": "u1"}}
            return {}

        async def next_event(self, **kwargs):
            return next(wire)

        def is_alive(self):
            return False

        def buffer_metrics(self):
            return {}

        async def close(self):
            pass

    store = Store()
    store.start_trajectory_record = AsyncMock(return_value="trace")
    store.finish_trajectory_record = AsyncMock()
    adapter = CodexRuntimeAdapter(
        store=store,
        external_trajectory_count=None if external_count is None else lambda: external_count,
        session_binding=Binding(),
        approval_bridge=ApprovalBridge(),
        workspace_cwd=str(tmp_path),
        codex_bin="codex",
        codex_home=str(tmp_path),
        client_factory=lambda **kw: FakeClient(),
    )
    outcome = asyncio.run(adapter.run(
        RunRequest(run_id="r1", messages=(
            ModelMessage("system", "instructions"), ModelMessage("assistant", "history"),
            ModelMessage("user", "reference", context_source="kb"), ModelMessage("user", "check"),
        ), budget=ExecutionBudget(max_tokens=0)),
        RunContext(token=Token(), progress=RuntimeProgress()),
    ))
    if external_count == 0:
        assert outcome.status == "failed"
        store.start_trajectory_record.assert_awaited_once()
        assert store.finish_trajectory_record.await_args.kwargs["error_code"] == "model_request_rejected"
        return
    assert outcome.status == "completed"
    if external_count:
        store.start_trajectory_record.assert_not_called()
        store.finish_trajectory_record.assert_not_called()
        return
    text_events = [
        (kind, payload.get("turn"), payload.get("text"), bool(payload.get("interim")))
        for kind, payload in emitted
        if kind in {"reasoning.delta", "reasoning.completed", "message.delta", "message.completed"}
    ]
    assert text_events == [
        ("reasoning.delta", 1, "分析中", False),
        ("reasoning.completed", 1, "分析中", False),
        ("message.delta", 1, "我先检查目录。", False),
        ("message.completed", 1, "我先检查目录。", True),
        ("message.delta", 2, "目录正常。", False),
        ("message.completed", 2, "目录正常。", False),
    ]
    assert [text for role, text in messages if role == "assistant" and text] == ["我先检查目录。", "目录正常。"]
    request = store.start_trajectory_record.await_args.args[3]
    assert request["mode"] == "original"
    assert not request["base_instructions_overridden"]
    assert all(message["role"] == "user" for message in request["messages"])
    assert "instructions" not in str(request["messages"])
    assert all(part in str(request["messages"]) for part in ("history", "reference", "check"))
    response = store.finish_trajectory_record.await_args.kwargs["response_snapshot"]
    assert response["text"] == "我先检查目录。\n\n目录正常。"
    assert response["tool_calls"][0]["id"] == "codex_exec_c1"

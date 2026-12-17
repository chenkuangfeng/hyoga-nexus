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
                    yield ModelChunk("done", finish_reason="tool_calls")
                finally:
                    finished.set()

        bridge = ModelBridge(Model(), 512, authorize)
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
            bridge.model.close.assert_awaited_once()
            with pytest.raises(httpx.ConnectError):
                await client.post(target, json=body, headers=headers)

    asyncio.run(exercise())

"""Run 私有的 Responses 回环入口。只翻译协议，不发起工具执行或修改模型路由。"""
import asyncio
from contextlib import asynccontextmanager
import json
import secrets
from uuid import uuid4

from aiohttp import web

from nexus_core.runtime import ModelMessage, ModelRequest, RuntimeFault, ToolCall, ToolDefinition


def _text(parts):
    if isinstance(parts, str):
        return parts
    if not isinstance(parts, list) or any(p.get("type") not in ("text", "input_text", "output_text") for p in parts):
        raise ValueError
    return "\n".join(p["text"] for p in parts)


def translate(body: dict, limit: int) -> tuple[ModelRequest, set[str]]:
    """投影完整历史。自定义文本工具包装成单参数函数，回传时还原原始文本。"""
    if body.get("previous_response_id") or not isinstance(body["input"], list):
        raise ValueError
    tools, custom, messages = [], set(), []
    for tool in body.get("tools", []):
        kind = tool["type"]
        if kind not in ("function", "custom"):
            # 不伪造供应商托管的搜索、图像生成等能力。
            continue
        name = tool["name"]
        if kind == "custom":
            custom.add(name)
            schema = {"type": "object", "properties": {"input": {"type": "string"}}, "required": ["input"]}
        else:
            schema = tool["parameters"]
        tools.append(ToolDefinition(name, tool.get("description") or "", schema))
    if body.get("instructions"):
        messages.append(ModelMessage("system", _text(body["instructions"])))
    for item in body["input"]:
        kind = item.get("type", "message")
        if kind == "message":
            role = item["role"]
            if role not in ("developer", "system", "assistant", "user"):
                raise ValueError
            messages.append(ModelMessage("system" if role == "developer" else role, _text(item["content"])))
        elif kind in ("function_call", "custom_tool_call"):
            args = item["arguments"] if kind == "function_call" else json.dumps({"input": item["input"]})
            call = ToolCall(item["call_id"], item["name"], args)
            previous = messages.pop() if messages and messages[-1].role == "assistant" else ModelMessage("assistant", "")
            messages.append(ModelMessage("assistant", previous.content, previous.tool_calls + (call,)))
        elif kind in ("function_call_output", "custom_tool_call_output"):
            messages.append(ModelMessage("tool", _text(item["output"]), tool_call_id=item["call_id"]))
        elif kind != "reasoning":
            raise ValueError
    return ModelRequest(tuple(messages), tuple(tools), limit, bool(body.get("parallel_tool_calls"))), custom


async def responses(model, request, custom):
    """将 Native 增量转为 Responses 事件。工具参数完整且结束原因正常后才交给 CLI。"""
    output, calls = [], []
    usage = done = current = None
    rid = "resp_" + uuid4().hex
    yield {"type": "response.created", "response": {"id": rid, "status": "in_progress", "output": []}}
    async for chunk in model.stream(request):
        if chunk.kind in ("text", "reasoning"):
            reasoning = chunk.kind == "reasoning"
            kind = "reasoning" if reasoning else "message"
            if not current or current["type"] != kind:
                if current:
                    yield {"type": "response.output_item.done", "item": current, "output_index": len(output)-1}
                current = {"type": kind, "id": "item_" + uuid4().hex}
                if reasoning:
                    current["summary"] = [{"type": "summary_text", "text": ""}]
                else:
                    current.update(role="assistant", content=[{"type": "output_text", "text": ""}])
                output.append(current)
                yield {"type": "response.output_item.added", "item": current, "output_index": len(output)-1}
            current["summary" if reasoning else "content"][0]["text"] += chunk.text
            yield {"type": "response.reasoning_summary_text.delta" if reasoning else "response.output_text.delta",
                   "item_id": current["id"], "output_index": len(output)-1, "delta": chunk.text,
                   "summary_index" if reasoning else "content_index": 0}
        elif chunk.kind == "tool_call":
            calls.append(chunk.tool_call)
        elif chunk.kind == "usage":
            usage = {"input_tokens": chunk.input_tokens_total, "output_tokens": chunk.usage.get("output", 0),
                     "total_tokens": chunk.total_tokens,
                     "input_tokens_details": {"cached_tokens": chunk.usage.get("cache_read", 0)}}
        elif chunk.kind == "done":
            done = chunk.finish_reason
    if done not in ("stop", "tool_calls"):
        raise RuntimeFault({"length": "model_output_exhausted", "content_filter": "model_content_filtered"}
                           .get(done, "model_stream_invalid"))
    if current:
        yield {"type": "response.output_item.done", "item": current, "output_index": len(output)-1}
    for call in calls:
        item = {"name": call.name, "id": "fc_" + uuid4().hex, "call_id": call.id}
        if call.name in custom:
            item.update(type="custom_tool_call", input=json.loads(call.arguments)["input"])
        else:
            item.update(type="function_call", arguments=call.arguments)
        output.append(item)
        yield {"type": "response.output_item.done", "item": item, "output_index": len(output)-1}
    response = {"id": rid, "status": "completed", "output": output}
    if usage:
        response["usage"] = usage
    yield {"type": "response.completed", "response": response}


class ModelBridge:
    """每次 Run 只允许一个活动请求。服务关闭时取消上游并释放模型。"""

    def __init__(self, model, limit, authorize):
        self.model, self.limit, self.authorize = model, limit, authorize
        self.key = secrets.token_urlsafe(32)
        self.failure = None
        self.busy = False

    async def handle(self, req):
        """验证访问令牌和授权，不向 CLI 传递上游错误正文。"""
        if not secrets.compare_digest(req.headers.get("Authorization", "").encode(), f"Bearer {self.key}".encode()):
            raise web.HTTPUnauthorized()
        if self.busy or self.failure:
            raise web.HTTPConflict()
        self.busy = True
        stream = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        try:
            request, custom = translate(await req.json(), self.limit)
            await self.authorize()
            await stream.prepare(req)
            async for event in responses(self.model, request, custom):
                await stream.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
        except RuntimeFault as exc:
            self.failure = exc.code
        except (ValueError, TypeError, AttributeError, KeyError):
            self.failure = "model_request_rejected"
        except (ConnectionError, asyncio.CancelledError):
            raise
        except Exception:
            self.failure = "model_response_failed"
        finally:
            self.busy = False
        if self.failure:
            if not stream.prepared:
                raise web.HTTPBadRequest()
            await stream.write(b'event: response.failed\ndata: {"type":"response.failed","response":{"status":"failed","error":{"code":"invalid_request_error","message":"model bridge failed"}}}\n\n')
        return stream

    @asynccontextmanager
    async def serve(self):
        """返回本次运行独享的回环地址，退出时无条件回收。"""
        app = web.Application(client_max_size=16 * 1024 * 1024)
        app.router.add_post("/v1/responses", self.handle)
        runner = web.AppRunner(app, access_log=None, handler_cancellation=True, shutdown_timeout=0.5)
        try:
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", 0).start()
            yield f"http://127.0.0.1:{runner.addresses[0][1]}/v1"
        finally:
            try:
                await runner.cleanup()
            finally:
                await self.model.close()

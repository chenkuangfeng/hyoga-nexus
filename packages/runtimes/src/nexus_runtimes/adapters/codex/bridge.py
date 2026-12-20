"""Run 私有的 Responses 回环入口。只翻译协议，不发起工具执行或修改模型路由。"""
import asyncio
from contextlib import asynccontextmanager
import json
import secrets
from typing import Any
from uuid import uuid4

from aiohttp import web

from nexus_context.tokens import estimate_tokens
from nexus_core.runtime import ModelMessage, ModelRequest, RuntimeFault, ToolCall, ToolDefinition


def _estimate_request_tokens(request: ModelRequest) -> int:
    """按实际转发的消息、历史调用和工具结构估算输入，独立于供应商结算。"""
    total = 0
    for message in request.messages:
        total += estimate_tokens(message.content) + 4
        for call in message.tool_calls:
            total += estimate_tokens(call.name) + estimate_tokens(call.arguments) + 4
    for tool in request.tools:
        total += (
            estimate_tokens(tool.name)
            + estimate_tokens(tool.description)
            + estimate_tokens(json.dumps(tool.parameters, ensure_ascii=False))
            + 8
        )
    return max(1, total)


def _request_snapshot(
    request: ModelRequest,
    custom: set[str],
    *,
    model_name: str,
    max_context_tokens: int,
    dynamic_names: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """只记录转换后的模型输入，排除 HTTP 请求头与回环凭据。"""
    return {
        "runtime": "codex",
        "source": "model_bridge",
        "model": model_name or "codex-bridge",
        "max_context_tokens": max_context_tokens,
        "messages": [
            {
                "role": message.role,
                "content": message.content,
                "tool_call_id": message.tool_call_id,
                "tool_calls": [
                    {"id": call.id, "name": call.name, "arguments": call.arguments}
                    for call in message.tool_calls
                ],
            }
            for message in request.messages
        ],
        "tools": [
            {
                "name": tool.name,
                "source": ("nexus_dynamic" if tool.name in dynamic_names else
                           "nexus_mcp" if tool.name.startswith(("mcp__nexus_platform__", "mcp__nexus__")) else "codex"),
                "description": tool.description,
                "parameters": tool.parameters,
                **({"custom": True} if tool.name in custom else {}),
            }
            for tool in request.tools
        ],
    }


def _text(parts):
    if isinstance(parts, str):
        return parts
    if not isinstance(parts, list) or any(p.get("type") not in ("text", "input_text", "output_text") for p in parts):
        raise ValueError
    return "\n".join(p["text"] for p in parts)


def translate(body: dict, limit: int, *, platform_names: set[str] | None = None) -> tuple[ModelRequest, set[str]]:
    """投影完整历史。自定义文本工具包装成单参数函数，回传时还原原始文本。"""
    if body.get("previous_response_id") or not isinstance(body["input"], list):
        raise ValueError
    tools, custom, messages = [], set(), []
    # Responses 将平台 MCP 按 namespace 分组，另外两个供应商协议只接受平铺的函数。
    # 仅为本次 CLI 声明的 Nexus 工具建立反向映射，保留其他命名空间原有的关闭策略。
    flat = []
    for group in body.get("tools", []):
        if group["type"] == "namespace" and group.get("name") in ("mcp__nexus_platform", "mcp__nexus"):
            for member in group["tools"]:
                if member["type"] != "function":
                    continue
                name = group["name"] + "__" + member["name"]
                flat.append({**member, "name": name})
                if platform_names is not None:
                    platform_names.add(name)
        else:
            flat.append(group)
    seen = set()
    for tool in flat:
        kind = tool["type"]
        if kind not in ("function", "custom"):
            # 不伪造供应商托管的搜索、图像生成等能力。
            continue
        name = tool["name"]
        if name in seen:
            raise ValueError
        seen.add(name)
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
            name = item["name"]
            if item.get("namespace") in ("mcp__nexus_platform", "mcp__nexus"):
                name = item["namespace"] + "__" + name
            call = ToolCall(item["call_id"], name, args)
            previous = messages.pop() if messages and messages[-1].role == "assistant" else ModelMessage("assistant", "")
            messages.append(ModelMessage("assistant", previous.content, previous.tool_calls + (call,)))
        elif kind in ("function_call_output", "custom_tool_call_output"):
            messages.append(ModelMessage("tool", _text(item["output"]), tool_call_id=item["call_id"]))
        elif kind != "reasoning":
            raise ValueError
    return ModelRequest(tuple(messages), tuple(tools), limit, bool(body.get("parallel_tool_calls"))), custom


async def responses(model, request, custom, capture: dict[str, Any] | None = None, *,
                    platform_names: set[str] | None = None):
    """将 Native 增量转为 Responses 事件。工具参数完整且结束原因正常后才交给 CLI。"""
    output, calls = [], []
    usage = done = current = None
    rid = "resp_" + uuid4().hex
    yield {"type": "response.created", "response": {"id": rid, "status": "in_progress", "output": []}}
    async for chunk in model.stream(request):
        if chunk.kind in ("text", "reasoning"):
            reasoning = chunk.kind == "reasoning"
            if capture is not None:
                capture["reasoning_parts" if reasoning else "text_parts"].append(chunk.text)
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
            if capture is not None:
                capture["calls"].append(chunk.tool_call)
        elif chunk.kind == "usage":
            input_total = int(chunk.input_tokens_total or 0)
            cached = min(input_total, int(chunk.usage.get("cache_read", 0)))
            output_tokens = int(chunk.usage.get("output", 0))
            total_tokens = int(chunk.total_tokens or 0)
            usage = {"input_tokens": input_total, "output_tokens": output_tokens,
                     "total_tokens": total_tokens,
                     "input_tokens_details": {"cached_tokens": cached}}
            if capture is not None:
                capture["input_tokens_total"] = input_total
                capture["total_tokens"] = total_tokens
                capture["usage"] = {
                    "input_tokens": input_total,
                    "cached_tokens": cached,
                    "uncached_input_tokens": max(0, input_total - cached),
                    "output_tokens": output_tokens,
                    "total_tokens": total_tokens,
                }
        elif chunk.kind == "done":
            done = chunk.finish_reason
            if capture is not None:
                capture["finish_reason"] = done
    if done not in ("stop", "tool_calls"):
        raise RuntimeFault({"length": "model_output_exhausted", "content_filter": "model_content_filtered"}
                           .get(done, "model_stream_invalid"))
    if current:
        yield {"type": "response.output_item.done", "item": current, "output_index": len(output)-1}
    for call in calls:
        item = {"name": call.name, "id": "fc_" + uuid4().hex, "call_id": call.id}
        if platform_names and call.name in platform_names:
            namespace, name = call.name.split("__", 2)[1:]
            item.update(namespace="mcp__" + namespace, name=name)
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

    def __init__(
        self,
        model,
        limit,
        authorize,
        *,
        store=None,
        turn: int = 1,
        model_name: str = "",
        max_context_tokens: int = 200000,
        base_tokens: int = 0,
        skills_root: str = "",
        dynamic_names: frozenset[str] = frozenset(),
    ):
        self.model, self.limit, self.authorize = model, limit, authorize
        self.dynamic_names = dynamic_names
        self.skills_root = skills_root
        self.store = store
        self.turn = turn
        self.model_name = model_name
        self.max_context_tokens = max_context_tokens
        self.base_tokens = base_tokens
        self.recorded_calls = 0
        self._cumulative_tokens = 0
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
        record_id: str | None = None
        completed_event = None
        cancelled = False
        capture: dict[str, Any] = {
            "text_parts": [],
            "reasoning_parts": [],
            "calls": [],
            "finish_reason": "",
            "input_tokens_total": None,
            "total_tokens": None,
            "usage": {},
        }
        try:
            platform_names: set[str] = set()
            request, custom = translate(await req.json(), self.limit, platform_names=platform_names)
            if self.skills_root:
                # CLI 自动生成的技能索引含宿主绝对路径。只处理指令，用户正文和工具结果保持原样。
                from dataclasses import replace
                request = replace(request, messages=tuple(
                    replace(message, content=message.content.replace(self.skills_root, "$CODEX_HOME/skills"))
                    if message.role == "system" and self.skills_root in message.content else message
                    for message in request.messages
                ))
            await self.authorize()
            if self.store is not None and hasattr(self.store, "start_trajectory_record"):
                record_id = await self.store.start_trajectory_record(
                    self.turn,
                    self.recorded_calls + 1,
                    _estimate_request_tokens(request),
                    _request_snapshot(
                        request,
                        custom,
                        model_name=self.model_name,
                        max_context_tokens=self.max_context_tokens,
                        dynamic_names=self.dynamic_names,
                    ),
                )
                self.recorded_calls += 1
            await stream.prepare(req)
            async for event in responses(self.model, request, custom, capture, platform_names=platform_names):
                # CLI 收到完成事件后可立即发起下一次请求，先持久化本次结果。
                if event["type"] == "response.completed":
                    completed_event = event
                    continue
                await stream.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
        except RuntimeFault as exc:
            self.failure = exc.code
        except (ValueError, TypeError, AttributeError, KeyError):
            self.failure = "model_request_rejected"
        except (ConnectionError, asyncio.CancelledError):
            cancelled = True
            raise
        except Exception:
            self.failure = "model_response_failed"
        finally:
            if record_id is not None and hasattr(self.store, "finish_trajectory_record"):
                call_total = capture["total_tokens"]
                if isinstance(call_total, int) and call_total > 0:
                    self._cumulative_tokens += call_total
                run_total = self.base_tokens + self._cumulative_tokens
                status = "completed" if (not self.failure and not cancelled) else "failed"
                err_code = None if status == "completed" else (self.failure or "cancelled")
                full_text = "".join(capture["text_parts"])
                full_reasoning = "".join(capture["reasoning_parts"])
                snapshot: dict[str, Any] = {
                    "runtime": "codex",
                    "source": "model_bridge",
                    "text": full_text,
                    "content": full_text[:4000],
                    "finish_reason": capture["finish_reason"],
                    "total_tokens": call_total,
                    "context_input_tokens": capture["input_tokens_total"],
                    "tool_calls": [
                        {"id": call.id, "name": call.name, "arguments": call.arguments}
                        for call in capture["calls"]
                    ],
                }
                if full_reasoning:
                    snapshot["reasoning"] = full_reasoning[:16000]
                try:
                    await self.store.finish_trajectory_record(
                        record_id,
                        status=status,
                        response_snapshot=snapshot,
                        usage=dict(capture["usage"]),
                        run_total_tokens=run_total,
                        error_code=err_code,
                    )
                except asyncio.CancelledError:
                    self.busy = False
                    raise
                except RuntimeFault as exc:
                    self.failure = exc.code
                except Exception:
                    self.failure = "runtime_error"
            self.busy = False
        if self.failure:
            if not stream.prepared:
                raise web.HTTPBadRequest()
            await stream.write(b'event: response.failed\ndata: {"type":"response.failed","response":{"status":"failed","error":{"code":"invalid_request_error","message":"model bridge failed"}}}\n\n')
        elif completed_event is not None:
            await stream.write(f"event: response.completed\ndata: {json.dumps(completed_event)}\n\n".encode())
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

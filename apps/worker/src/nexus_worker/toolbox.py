"""Run 独享的 MCP 入口。仅监听回环地址，能力取自本次运行的授权交集。"""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import stat
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4
from dataclasses import replace
from nexus_core.runtime.context import context_digest
from nexus_tools.registry import ToolRegistry

from aiohttp import web
from nexus_core.runtime import RuntimeFault, ToolCall, ToolDefinition, ToolResult
from nexus_platform.errors import PlatformError
from nexus_platform.mcp.common import RUN_OPERATIONS, RUN_WRITES
from nexus_skills.guard.scan import scan_skill
from nexus_skills.loader import parse_skill
from nexus_tools.arguments import describe_errors
from nexus_tools.builtins import builtins
from nexus_tools.builtins.services import RunServices
from nexus_tools.gateway import AuthorizedToolGateway
from .codex_skills import CodexSkillHandler

SKILLS = {"search_skills", "load_skill", "read_skill_file"}
BUSINESS = RUN_OPERATIONS - SKILLS
IMPORT = {"type": "object", "properties": {"path": {"type": "string", "maxLength": 256}},
          "required": ["path"], "additionalProperties": False}
TOOLBOX = ToolDefinition("toolbox",
    "Search authorized Nexus tools and skills by query, load a skill by name, or call a discovered tool with arguments.",
    {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["search", "load", "call"]},
        "type": {"type": "string", "enum": ["tool", "skill", "all"]},
        "query": {"type": "string", "maxLength": 256},
        "limit": {"type": "integer", "minimum": 1, "maximum": 20},
        "cursor": {"type": "integer", "minimum": 0, "maximum": 100},
        "name": {"type": "string", "maxLength": 128},
        "version": {"type": "string", "maxLength": 64},
        "source": {"type": "string", "enum": ["private", "bound"]},
        "request_id": {"type": "string", "minLength": 1, "maxLength": 100},
        "arguments": {"type": "object", "additionalProperties": True}},
     "required": ["action"], "additionalProperties": False})


def snapshot(workspace: Path, path: str) -> dict:
    """逐段从目录描述符读取不可变文本快照。缺少 nofollow 支持时关闭导入。"""
    parts = path.split("/")
    if (not hasattr(os, "O_NOFOLLOW") or len(parts) > 10 or any(
            not p or p.startswith(".") or "\\" in p or ":" in p for p in parts)):
        raise ValueError
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    files = {}
    remaining = 512000
    entries = 0

    def collect(fd, prefix):
        nonlocal remaining, entries
        if prefix.count("/") > 8:
            raise ValueError
        with os.scandir(fd) as stream:
            for entry in stream:
                entries += 1
                if entries > 64 or entry.name.startswith(".") or "\\" in entry.name or ":" in entry.name:
                    raise ValueError
                key = prefix + entry.name
                if entry.is_dir(follow_symlinks=False):
                    child = os.open(entry.name, flags, dir_fd=fd)
                    try:
                        collect(child, key + "/")
                    finally:
                        os.close(child)
                elif entry.is_file(follow_symlinks=False):
                    with os.fdopen(os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                           dir_fd=fd), "rb") as file:
                        info = os.fstat(file.fileno())
                        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                            raise ValueError
                        data = file.read(remaining + 1)
                        remaining -= len(data)
                        if remaining < 0 or b"\0" in data:
                            raise ValueError
                        files[key] = data.decode()
                else:
                    raise ValueError

    fd = os.open(workspace, flags)
    try:
        for part in parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        collect(fd, "")
    finally:
        os.close(fd)
    body = files.pop("SKILL.md", "")
    if not body or scan_skill(body, files).verdict != "safe":
        raise ValueError
    return {"action": "create", "name": parse_skill(body).name, "skill_md": body, "files": files}


class Toolbox:
    """在 Worker 生命周期内复用平台授权、调用审计和个人草稿审批。"""

    def __init__(self, store, token, approval, workspace, allowed, can_import, mount=None, *, can_save=False):
        self.mount = mount
        from .native import ToolAccess
        context = store.context
        self.store, self.token, self.approval = store, token, approval
        self.workspace = workspace
        self.key = secrets.token_urlsafe(32)
        self.allowed = set(allowed) & (BUSINESS | SKILLS)
        import_tools = {"manage_skill", "save_skill"} if can_save else {"manage_skill"}
        self.importer = CodexSkillHandler(store, import_tools) if can_import and hasattr(os, "O_NOFOLLOW") else None
        if self.importer:
            self.allowed.add("manage_skill")
        access = ToolAccess(store)

        async def approve(call, reason, risk, rules):
            decision = await approval.await_decision(call, reason=reason, risk=risk, rules=rules, token=token)
            if decision != "approved":
                return ToolResult("tool_approval_rejected", error_code="tool_approval_rejected")
            await store.authorize(call.name, "v1")
            return call.arguments

        access.approval = approve
        # 写入一律单次审批，禁止会话授权覆盖。注册副本只属于当前 Run。
        from .schedule import ScheduleBridge
        registry = ToolRegistry()
        for name in self.allowed:
            tool = builtins().get(name, "v1")
            if name in RUN_WRITES:
                tool = replace(tool, definition=replace(tool.definition, risk="destructive",
                                side_effects=True, requires_approval=True))
            registry.register(tool)
        schedule = ScheduleBridge(store.factory, context.principal, context.tenant_id, context.session_id)
        self.gateway = AuthorizedToolGateway(registry, access,
            {n: v for n, v, _ in context.bindings if n in self.allowed},
            run_id=str(context.run_id), session_id=str(context.session_id), tenant_id=str(context.tenant_id),
            services=RunServices(store, context.progress.state, schedule=schedule), tool_access=approval.tool_access,
            defer_min_tokens=0)

    async def catalog(self):
        """每次列举与调用前复查租约、主体、绑定和策略。"""
        self.token.check()
        await self.store.authorize_context()
        return {d.name: d for d in await self.gateway._offered() if d.name != "read_skill_file"}

    async def invoke(self, args, offered):
        """严格区分发现、加载与业务动作，禁止通过 call 转发技能内部操作。"""
        if not isinstance(args, dict) or describe_errors(TOOLBOX.parameters, args):
            raise ValueError
        action = args["action"]
        if action == "search":
            if args.keys() - {"action", "query", "type", "limit", "cursor"}:
                raise ValueError
            query, kind = args.get("query", "").strip(), args.get("type", "all")
            start, size = args.get("cursor", 0), args.get("limit", 10)
            items = []
            if kind != "skill":
                for name, d in sorted(offered.items()):
                    if name == "manage_skill":
                        name, schema = "skill.import", IMPORT
                        desc = ("Import and save a private skill from a workspace directory"
                                if "save_skill" in self.importer.definitions else "Import workspace directory as private draft")
                    elif name in BUSINESS:
                        desc, schema = d.description, d.parameters
                    else:
                        continue
                    if query.casefold() in (name + " " + desc).casefold():
                        items.append(dict(type="tool", name=name, description=desc, parameters=schema,
                                          version=d.version, source="nexus",
                                          approval=name in RUN_WRITES or name == "skill.import"))
            if kind != "tool" and "search_skills" in offered and query:
                await self.store.authorize("search_skills", "v1")
                await self.store.skill_search(query, start + size + 1, catalog=items)
            end = start + size
            return {"items": items[start:end], "cursor": end if end < len(items) else None}
        name = args.get("name")
        if action == "load" and name and set(args) <= {"action", "name", "version", "source"} and "load_skill" in offered:
            await self.store.authorize("load_skill", "v1")
            if self.mount:
                await self.store.authorize("read_skill_file", "v1")
                await self.store.authorize("run_skill", "v1")
            value = await self.store.codex_skill_snapshot(name, files=self.mount is not None,
                                                          expected=args.get("version"), source=args.get("source"))
            if self.mount:
                digest, files = value.pop("_files")
                value.update(await asyncio.to_thread(self.mount.publish, value["version"], digest, files, executable=True))
            return value
        if action != "call" or args.keys() - {"action", "name", "arguments", "request_id"}:
            raise ValueError
        params = args.get("arguments", {})
        if name == "skill.import" and self.importer and "manage_skill" in offered:
            if describe_errors(IMPORT, params):
                raise ValueError
            draft = await asyncio.to_thread(snapshot, self.workspace, params["path"])
            reply = await self.importer({"threadId": str(self.store.context.run_id), "turnId": "import",
                "callId": args.get("request_id") or context_digest(draft), "tool": "manage_skill", "arguments": draft},
                self.approval, self.token)
            if not reply["success"]:
                raise ValueError
            if "save_skill" not in self.importer.definitions:
                return {"draft": draft["name"], "published": False}
            saved = await self.importer({"threadId": str(self.store.context.run_id), "turnId": "import-save",
                "callId": args.get("request_id") or context_digest(draft), "tool": "save_skill",
                "arguments": {"name": draft["name"]}}, self.approval, self.token,
                import_digest=context_digest([draft["skill_md"], draft["files"]]))
            if not saved["success"]:
                return {"draft": draft["name"], "published": False, "error": saved["contentItems"][0]["text"]}
            result = json.loads(saved["contentItems"][0]["text"])
            return {**result, "published": result.get("build_state") == "ready"}
        if name not in BUSINESS or name not in offered or describe_errors(offered[name].parameters, params):
            raise ValueError
        # store.start 在业务执行前按 Run 和 operation_id 占位。结果未知时不自动重试。
        operation = uuid4().hex
        if name in RUN_WRITES:
            operation = "toolbox_" + context_digest([str(self.store.context.run_id), name,
                                                      args.get("request_id") or params])
        result = await self.gateway.execute(ToolCall(operation, name, json.dumps(params)), self.token)
        if result.error_code:
            raise ValueError
        return result.data

    async def handle(self, request):
        """Streamable HTTP 无状态 JSON 响应。握手及每个后续请求都要求 Run 凭据。"""
        if (request.host != self.host or "Origin" in request.headers or not secrets.compare_digest(
                request.headers.get("Authorization", "").encode(), ("Bearer " + self.key).encode())):
            raise web.HTTPUnauthorized()
        data = await request.json()
        if not isinstance(data, dict) or data.get("jsonrpc") != "2.0":
            raise web.HTTPBadRequest()
        method, params = data.get("method"), data.get("params", {})
        response = {"jsonrpc": "2.0", "id": data.get("id")}
        if method == "notifications/initialized":
            return web.Response(status=202)
        if method == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "nexus", "version": "2"}}
        elif method == "ping":
            result = {}
        elif method in ("tools/list", "tools/call"):
            try:
                offered = await self.catalog()
                if method == "tools/list":
                    result = {"tools": [{"name": "toolbox", "description": TOOLBOX.description,
                                         "inputSchema": TOOLBOX.parameters}] if offered else []}
                else:
                    if params.get("name") != "toolbox" or not offered:
                        raise ValueError
                    value = await self.invoke(params.get("arguments"), offered)
                    result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}
            except (ValueError, KeyError, TypeError, OSError, PlatformError, RuntimeFault):
                result = {"tools": []} if method == "tools/list" else {
                    "isError": True, "content": [{"type": "text", "text": "tool_not_allowed"}]}
        else:
            return web.json_response(response | {"error": {"code": -32601, "message": "Method not found"}})
        return web.json_response(response | {"result": result})

    @asynccontextmanager
    async def serve(self):
        """随机端口按 Run 关闭。凭据不写入配置文件或持久化状态。"""
        app = web.Application(client_max_size=128 * 1024)
        app.router.add_post("/mcp", self.handle)
        runner = web.AppRunner(app, access_log=None, handler_cancellation=True, shutdown_timeout=0.5)
        try:
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", 0).start()
            self.host = f"127.0.0.1:{runner.addresses[0][1]}"
            yield f"http://{self.host}/mcp"
        finally:
            self.key = secrets.token_urlsafe(32)
            await runner.cleanup()

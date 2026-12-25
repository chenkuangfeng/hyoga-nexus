"""Run 独享的 MCP 入口。仅监听回环地址，能力取自本次运行的授权交集。

``toolbox`` 按本轮授权动态描述已开放的业务工具与技能参数；需要平台沙箱的技能脚本由独立的
``run_skill`` 工具执行，``toolbox.call`` 不转发任意命令。
"""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import stat
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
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
IMPORT = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "minLength": 1, "maxLength": 64,
                 "description": "Skill name to sync; looks up skill-drafts/<name>/, .agents/skills/<name>/, then .codex/skills/<name>/ when path is omitted."},
        "path": {"type": "string", "maxLength": 256,
                 "description": "Skill directory path (supports skill-drafts/<name>, .agents/skills/<name>, .codex/skills/<name>, or a workspace-relative directory)."},
        "save": {"type": "boolean",
                 "description": "Save as a private skill version after syncing (default true; false syncs draft only)."},
    },
    "additionalProperties": False,
}
AUTHORING_NAMES = {"manage_skill", "skill.import", "save_skill", "rollback_skill"}
# propose_memory_draft 与 Native 一致免人工审批（仅提交待审核草稿），仅真正副作用写操作要求逐次审批。
APPROVAL_WRITES = frozenset({"schedule_manage"})
PERMISSION_CODES = {"tool_not_allowed", "tool_authorization_denied", "memory_disabled"}


class ToolboxArgumentError(ValueError):
    """Arguments do not match the toolbox or an authorized target tool's schema."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ToolboxCallError(RuntimeError):
    """An authorized call returned a stable error code or a user-facing refusal."""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.message = message
        self.code = code


_IMPORT_ROOT_FILES = frozenset({"SKILL.md", "requirements.txt", "package.json", "package-lock.json"})
_IMPORT_ATTACHMENT_DIRS = ("references/", "refs/", "scripts/", "assets/", "templates/")
_IMPORT_IGNORED_DIRS = frozenset({"__pycache__"})
_IMPORT_IGNORED_FILES = frozenset({"agents/openai.yaml"})
_IMPORT_IGNORED_SUFFIXES = (".pyc", ".pyo")


def _safe_skill_segment(name: str) -> str:
    if not isinstance(name, str) or not name or len(name) > 64 or name.startswith(".") or any(
            ch in "/\\:" for ch in name):
        raise ValueError("skill name must be a single non-hidden directory name")
    return name


def _resolve_import_source(workspace: Path, path: str, codex_home: Path | None = None) -> tuple[Path, list[str]]:
    """把导入路径锚定到允许的用户隔离根目录：workspace 或当前用户的 codex_home/skills。"""
    from nexus_sandbox.paths import managed
    parts = path.split("/")
    if not parts or any(not p or "\\" in p or ":" in p for p in parts):
        raise ValueError("path must be a readable skill directory inside the user workspace")
    # 显式白名单支持 Codex 官方工作区级（.agents/skills/<name>）与用户级（.codex/skills/<name>）目录。
    if len(parts) == 3 and parts[0] == ".agents" and parts[1] == "skills":
        return workspace, [".agents", "skills", _safe_skill_segment(parts[2])]
    if len(parts) == 3 and parts[0] == ".codex" and parts[1] == "skills":
        if codex_home is None:
            raise ValueError("codex user skills directory is unavailable")
        return codex_home, ["skills", _safe_skill_segment(parts[2])]
    if managed(parts):
        raise ValueError(
            "skills/, sessions/, home/, and tmp/ are reserved directories; "
            "use skill-drafts/<name>/, .agents/skills/<name>/, or .codex/skills/<name>/"
        )
    if len(parts) > 10 or any(p.startswith(".") for p in parts):
        raise ValueError("path must be a readable skill directory inside the user workspace")
    return workspace, parts


def _locate_skill_by_name(workspace: Path, name: str, codex_home: Path | None = None) -> str:
    """按 skill-drafts -> .agents/skills -> .codex/skills 顺序定位同名技能目录。"""
    clean = _safe_skill_segment(name)
    candidates: list[tuple[str, Path]] = [
        (f"skill-drafts/{clean}", workspace / "skill-drafts" / clean),
        (f".agents/skills/{clean}", workspace / ".agents" / "skills" / clean),
    ]
    if codex_home is not None:
        candidates.append((f".codex/skills/{clean}", codex_home / "skills" / clean))
    for label, candidate in candidates:
        if os.path.lexists(candidate) and not candidate.is_symlink() and candidate.is_dir():
            return label
    raise ValueError(
        f"skill directory '{clean}' not found under skill-drafts/, .agents/skills/, or .codex/skills/"
    )


def snapshot(workspace: Path, path: str, *, codex_home: Path | None = None) -> dict:
    """逐段从目录描述符读取不可变文本快照。拒绝链接与越界，兼容官方技能目录并校验附件白名单。"""
    if not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("path must be a readable skill directory inside the user workspace")
    root_dir, parts = _resolve_import_source(workspace, path, codex_home=codex_home)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    files = {}
    remaining = 512000
    entries = 0

    def collect(fd, prefix):
        nonlocal remaining, entries
        if prefix.count("/") > 8:
            raise ValueError("skill directory nesting is too deep")
        with os.scandir(fd) as stream:
            for entry in stream:
                if entry.name.startswith("."):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name in _IMPORT_IGNORED_DIRS:
                        continue
                    entries += 1
                    if entries > 64 or "\\" in entry.name or ":" in entry.name:
                        raise ValueError("skill directory has too many entries or invalid names")
                    key = prefix + entry.name
                    child = os.open(entry.name, flags, dir_fd=fd)
                    try:
                        collect(child, key + "/")
                    finally:
                        os.close(child)
                elif entry.is_file(follow_symlinks=False):
                    if entry.name.endswith(_IMPORT_IGNORED_SUFFIXES):
                        continue
                    key = prefix + entry.name
                    if key in _IMPORT_IGNORED_FILES:
                        continue
                    entries += 1
                    if entries > 64 or "\\" in entry.name or ":" in entry.name:
                        raise ValueError("skill directory has too many entries or invalid names")
                    if key not in _IMPORT_ROOT_FILES and not key.startswith(_IMPORT_ATTACHMENT_DIRS):
                        raise ValueError(
                            f"unsupported file path {key}: allowed files are SKILL.md, requirements.txt, "
                            "package.json, package-lock.json, or under references/, refs/, scripts/, assets/, templates/"
                        )
                    with os.fdopen(os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                           dir_fd=fd), "rb") as file:
                        info = os.fstat(file.fileno())
                        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                            raise ValueError(f"unsupported link or special file: {key}")
                        data = file.read(remaining + 1)
                        remaining -= len(data)
                        if remaining < 0 or b"\0" in data:
                            raise ValueError(f"file too large or binary: {key}")
                        files[key] = data.decode("utf-8")
                else:
                    raise ValueError(f"symlinks are not allowed in skill directory: {prefix}{entry.name}")

    fd = os.open(root_dir, flags)
    try:
        for part in parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        collect(fd, "")
    finally:
        os.close(fd)
    body = files.pop("SKILL.md", "")
    if not body:
        raise ValueError("SKILL.md is required in the skill directory")
    parsed = parse_skill(body)
    scan = scan_skill(body, files)
    findings = [{"rule": f.rule, "severity": f.severity, "path": f.path, "detail": f.detail}
                for f in scan.findings[:10]]
    if scan.verdict == "dangerous":
        summary = "; ".join(f"{f['path']}: {f['detail']}" for f in findings[:5]) or "dangerous content detected"
        raise ValueError(f"skill scan rejected ({scan.verdict}): {summary}")
    return {
        "action": "sync",
        "name": parsed.name,
        "skill_md": body,
        "files": files,
        "_scan": {"verdict": scan.verdict, "findings": findings},
    }


def compact_signature(definition: ToolDefinition) -> str:
    """One-line compact signature: ``name(required*:type, optional?:type) — purpose``."""
    schema = definition.parameters if isinstance(definition.parameters, dict) else {}
    properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    required = set(schema.get("required") or [])
    fields = []
    for name in sorted(properties, key=lambda item: (item not in required, item)):
        meta = properties[name] if isinstance(properties[name], dict) else {}
        kind = meta.get("type")
        if kind is None and isinstance(meta.get("enum"), list):
            kind = "enum"
        if isinstance(kind, list):
            kind = "|".join(str(part) for part in kind)
        text = f"{name}{'*' if name in required else '?'}:{kind or 'any'}"
        values = meta.get("enum")
        if isinstance(values, list) and values:
            text += "[" + "|".join(str(value) for value in values[:6]) + "]"
        fields.append(text)
    purpose = " ".join(str(definition.description or "").split())[:240]
    return f"{definition.name}(" + ", ".join(fields) + ")" + (f" — {purpose}" if purpose else "")


def toolbox_definition(offered: dict[str, ToolDefinition], *, skills: bool, callable_tools: bool) -> ToolDefinition:
    """Build the model-facing ``toolbox`` schema and description for this Run's authorization."""
    lines = [compact_signature(definition) for _, definition in sorted(offered.items())]
    description = (
        "Search authorized Nexus tools and skills, load a skill by name, or call a discovered tool "
        "with arguments."
    )
    if lines:
        description += "\nAuthorized tools:\n" + "\n".join(f"- {line}" for line in lines)
    if skills:
        description += ("\nSkills: use action=\"load\" with name (and optional version/source) to read an "
                        "authorized skill; use action=\"search\" to find more.")
    if callable_tools:
        description += ("\nUse action=\"call\" with name and arguments. Pass request_id for writes to keep the "
                        "operation idempotent; use action=\"search\" when a nested argument needs its full JSON Schema.")
    actions = ["search"]
    if skills:
        actions.append("load")
    if callable_tools:
        actions.append("call")
    types = ["tool"]
    if skills:
        types.extend(["skill", "all"])
    properties: dict[str, Any] = {
        "action": {"type": "string", "enum": actions,
                   "description": "search: find tools/skills; load: read a skill; call: invoke an authorized tool."},
        "type": {"type": "string", "enum": types, "description": "Narrow a search to tools, skills or both."},
        "query": {"type": "string", "maxLength": 256, "description": "Keyword used by search."},
        "limit": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Maximum search results."},
        "cursor": {"type": "integer", "minimum": 0, "maximum": 100, "description": "Pagination offset for search."},
        "name": {"type": "string", "maxLength": 128,
                 "description": "Skill name for load, or authorized tool name for call."},
        "version": {"type": "string", "maxLength": 64, "description": "Optional skill version for load."},
        "path": {"type": "string", "maxLength": 200, "description": "Read a listed text resource with load."},
        "source": {"type": "string", "enum": ["private", "bound"], "description": "Optional skill source for load."},
        "request_id": {"type": "string", "minLength": 1, "maxLength": 100,
                       "description": "Stable idempotency key; send it for write operations."},
        "arguments": {"type": "object", "additionalProperties": True,
                      "description": "Arguments object required by call, matching the target tool schema."},
    }
    required = ["action"]
    return ToolDefinition("toolbox", description,
                          {"type": "object", "properties": properties, "required": required,
                           "additionalProperties": False})


class Toolbox:
    """在 Worker 生命周期内复用平台授权、调用审计和个人草稿审批。"""

    def __init__(self, store, token, approval, workspace, allowed, *, authoring=None,
                 run_skill_enabled=False, codex_home: Path | None = None):
        from .native import ToolAccess
        context = store.context
        self.store, self.token, self.approval = store, token, approval
        self.workspace = workspace
        self.codex_home = codex_home
        self.key = secrets.token_urlsafe(32)
        self.allowed = set(allowed) & (BUSINESS | SKILLS)
        self.handler: CodexSkillHandler | None = authoring
        self.run_skill_enabled = bool(run_skill_enabled and authoring is not None
                                      and "run_skill" in authoring.definitions)
        self.authoring: dict[str, ToolDefinition] = {}
        if authoring is not None:
            if "manage_skill" in authoring.definitions:
                self.authoring["skill.import"] = ToolDefinition(
                    "skill.import",
                    "Sync a skill directory from skill-drafts/<name>/, .agents/skills/<name>/, .codex/skills/<name>/, "
                    "or a workspace path into a platform private skill draft and optionally save it as the next version" if
                    "save_skill" in authoring.definitions else
                    "Sync a skill directory from skill-drafts/<name>/, .agents/skills/<name>/, .codex/skills/<name>/, "
                    "or a workspace path into a platform private skill draft",
                    IMPORT,
                )
            for name in ("manage_skill", "save_skill", "rollback_skill"):
                if name in authoring.definitions:
                    self.authoring[name] = authoring.definitions[name]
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
            if name in APPROVAL_WRITES:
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
        offered = {d.name: d for d in await self.gateway._offered() if d.name != "read_skill_file"}
        offered.update(self.authoring)
        return offered

    @property
    def callable_tools(self) -> bool:
        return bool(self.allowed or self.authoring)

    @property
    def skills_available(self) -> bool:
        return "load_skill" in self.allowed

    async def _invoke_authoring(self, name: str, params: dict, request_id: str | None) -> dict:
        """Route an authorized skill operation through the shared approval and receipt path."""
        assert self.handler is not None
        key = request_id or context_digest([str(self.store.context.run_id), name, params])
        reply = await self.handler(
            {"threadId": str(self.store.context.run_id), "turnId": "toolbox", "callId": key,
             "tool": name, "arguments": params},
            self.approval, self.token,
        )
        text = reply["contentItems"][0]["text"] if reply.get("contentItems") else "tool_not_allowed"
        if not reply.get("success"):
            code = text if len(text) <= 80 else "skill_operation_failed"
            raise ToolboxCallError(text, code)
        try:
            return json.loads(text)
        except ValueError:
            return {"result": text}

    async def invoke(self, args, offered):
        """严格区分发现、加载与业务动作，禁止通过 call 转发技能内部操作。"""
        schema = toolbox_definition(offered, skills=self.skills_available,
                                    callable_tools=self.callable_tools).parameters
        invalid = describe_errors(schema, args)
        if not isinstance(args, dict) or invalid:
            raise ToolboxArgumentError(invalid or "Arguments must be a JSON object")
        action = args["action"]
        if action == "search":
            if args.keys() - {"action", "query", "type", "limit", "cursor"}:
                raise ToolboxArgumentError("search accepts query, type, limit and cursor only")
            query, kind = args.get("query", "").strip(), args.get("type", "all")
            start, size = args.get("cursor", 0), args.get("limit", 10)
            items = []
            if kind != "skill":
                for name, d in sorted(offered.items()):
                    if name in BUSINESS:
                        desc, schema = d.description, d.parameters
                    elif name in self.authoring:
                        desc, schema = d.description, d.parameters
                    else:
                        continue
                    if query.casefold() in (name + " " + desc).casefold():
                        items.append(dict(type="tool", name=name, description=desc, parameters=schema,
                                          version=d.version, source="nexus",
                                          approval=name in APPROVAL_WRITES))
            if kind != "tool" and "search_skills" in offered and query:
                await self.store.authorize("search_skills", "v1")
                await self.store.skill_search(query, start + size + 1, catalog=items)
            end = start + size
            return {"items": items[start:end], "cursor": end if end < len(items) else None}
        name = args.get("name")
        if action == "load":
            if not isinstance(name, str) or not name or set(args) - {"action", "name", "version", "source", "path"}:
                raise ToolboxArgumentError("load requires name and accepts optional version, source and path")
            if "load_skill" not in offered:
                raise ToolboxCallError("tool_not_allowed", "tool_not_allowed")
            await self.store.authorize("load_skill", "v1")
            can_read_files = "read_skill_file" in self.allowed
            if "path" in args:
                if not can_read_files:
                    raise ToolboxCallError("tool_not_allowed", "tool_not_allowed")
                if not isinstance(args["path"], str) or not args["path"] or len(args["path"]) > 200:
                    raise ToolboxArgumentError("load requires a listed resource path")
            if can_read_files:
                await self.store.authorize("read_skill_file", "v1")
            return await self.store.codex_skill_snapshot(
                name, path=args.get("path"), expected=args.get("version"), source=args.get("source"),
                list_files=can_read_files)
        if action != "call":
            raise ToolboxCallError("tool_not_allowed", "tool_not_allowed")
        if set(args) - {"action", "name", "arguments", "request_id"}:
            raise ToolboxArgumentError("call accepts name, arguments and optional request_id only")
        params = args.get("arguments", {})
        if not isinstance(params, dict):
            raise ToolboxArgumentError("arguments must be a JSON object")
        if name == "skill.import" and "skill.import" in offered:
            if describe_errors(IMPORT, params):
                raise ToolboxArgumentError(describe_errors(IMPORT, params))
            try:
                if params.get("path"):
                    target_path = params["path"]
                elif params.get("name"):
                    target_path = await asyncio.to_thread(
                        _locate_skill_by_name, self.workspace, params["name"], self.codex_home
                    )
                else:
                    raise ValueError(
                        "provide either `name` (in skill-drafts/, .agents/skills/, or .codex/skills/) or `path`"
                    )
                draft = await asyncio.to_thread(snapshot, self.workspace, target_path, codex_home=self.codex_home)
            except ValueError as exc:
                raise ToolboxArgumentError(
                    str(exc) or "path must be a readable skill directory inside the user workspace"
                ) from None
            except OSError:
                raise ToolboxArgumentError(
                    "path must be a readable skill directory inside the user workspace") from None
            scan_report = draft.pop("_scan", None)
            assert self.handler is not None
            reply = await self.handler(
                {"threadId": str(self.store.context.run_id), "turnId": "import",
                 "callId": args.get("request_id") or context_digest(draft), "tool": "manage_skill",
                 "arguments": draft},
                self.approval, self.token,
            )
            if not reply["success"]:
                raise ToolboxArgumentError(reply["contentItems"][0]["text"])
            synced_report = json.loads(reply["contentItems"][0]["text"])
            should_save = params.get("save", True) is not False
            if not should_save or "save_skill" not in self.handler.definitions:
                return {**synced_report, "draft": draft["name"], "scan": scan_report, "published": False}
            saved = await self.handler(
                {"threadId": str(self.store.context.run_id), "turnId": "import-save",
                 "callId": args.get("request_id") or context_digest(draft), "tool": "save_skill",
                 "arguments": {"name": draft["name"]}},
                self.approval, self.token, import_digest=context_digest([draft["skill_md"], draft["files"]]),
            )
            if not saved["success"]:
                return {**synced_report, "draft": draft["name"], "scan": scan_report, "published": False,
                        "error": saved["contentItems"][0]["text"]}
            result = json.loads(saved["contentItems"][0]["text"])
            return {**result, "scan": scan_report,
                    "published": result.get("build_state") == "ready" or bool(result.get("unchanged"))}
        if name in AUTHORING_NAMES and name in offered:
            return await self._invoke_authoring(name, params, args.get("request_id"))
        if name not in BUSINESS or name not in offered:
            raise ToolboxCallError("tool_not_allowed", "tool_not_allowed")
        invalid = describe_errors(offered[name].parameters, params)
        if invalid:
            raise ToolboxArgumentError(
                invalid + "\n该工具参数：" + compact_signature(offered[name]))
        # store.start 在业务执行前按 Run 和 operation_id 占位。结果未知时不自动重试。
        operation = uuid4().hex
        if name in RUN_WRITES:
            operation = "toolbox_" + context_digest([str(self.store.context.run_id), name,
                                                      args.get("request_id") or params])
        result = await self.gateway.execute(ToolCall(operation, name, json.dumps(params)), self.token)
        if result.error_code:
            raise ToolboxCallError(result.error_code, result.error_code)
        return result.data

    async def invoke_run_skill(self, args) -> str:
        """Run one authorized skill script in the platform sandbox, never through ``toolbox.call``."""
        if not self.run_skill_enabled or self.handler is None:
            raise ToolboxCallError("tool_not_allowed", "tool_not_allowed")
        definition = self.handler.definitions["run_skill"]
        invalid = describe_errors(definition.parameters, args)
        if not isinstance(args, dict) or invalid:
            raise ToolboxArgumentError(invalid or "Arguments must be a JSON object")
        key = context_digest([str(self.store.context.run_id), "run_skill", args])
        reply = await self.handler(
            {"threadId": str(self.store.context.run_id), "turnId": "run_skill", "callId": key,
             "tool": "run_skill", "arguments": args},
            self.approval, self.token,
        )
        text = reply["contentItems"][0]["text"] if reply.get("contentItems") else "tool_not_allowed"
        if not reply.get("success"):
            raise ToolboxCallError(text, text if len(text) <= 80 else "skill_execution_failed")
        return text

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
                    tools = []
                    if offered:
                        tools.append({"name": "toolbox", "description": toolbox_definition(
                            offered, skills=self.skills_available, callable_tools=self.callable_tools).description,
                            "inputSchema": toolbox_definition(
                                offered, skills=self.skills_available,
                                callable_tools=self.callable_tools).parameters})
                    if self.run_skill_enabled and self.handler is not None:
                        definition = self.handler.definitions["run_skill"]
                        tools.append({"name": "run_skill", "description": definition.description,
                                      "inputSchema": definition.parameters})
                    result = {"tools": tools}
                else:
                    name = params.get("name")
                    arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                    if name == "toolbox" and offered:
                        value = await self.invoke(arguments, offered)
                        result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}
                    elif name == "run_skill" and self.run_skill_enabled:
                        result = {"content": [{"type": "text", "text": await self.invoke_run_skill(arguments)}]}
                    else:
                        raise ToolboxCallError("tool_not_allowed", "tool_not_allowed")
            except ToolboxArgumentError as exc:
                result = {"isError": True, "content": [{"type": "text", "text": exc.message[:1000]}]}
            except ToolboxCallError as exc:
                code = "tool_not_allowed" if exc.code in PERMISSION_CODES else exc.code
                text = "tool_not_allowed" if code == "tool_not_allowed" else exc.message[:1000]
                result = {"isError": True, "content": [{"type": "text", "text": text}]}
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

"""Native 公开工具网关。每轮从原始授权集合投影，调度和执行共用相同的操作解析。"""
import json
import re
from dataclasses import replace

from nexus_core.native import BUILTIN_TOOL_NAMES
from nexus_core.native.public_tools import ACTIONS, SKILL_AUTHORING
from nexus_core.native.tool_guidance import annotate, purpose
from nexus_core.runtime import ToolResult
from .gateway import AuthorizedToolGateway

SIGNALS = {
    "web_fetch": r"https?://|网页|抓取|fetch",
    "web_search": r"联网|上网|搜网|搜索引擎|最新|web.search|internet",
    "knowledge": r"知识|文档|资料库|knowledge|document|\bkb\b",
    "memory": r"记忆|记住|偏好|记得|memory|remember|forget",
    "history": r"历史|上次|聊天记录|会话|history|conversation",
    "schedule": r"定时|提醒|周期|每天|每周|计划任务|schedule|cron|remind",
    "ask_user": r"询问|问我|澄清|选择|ask.user|clarify",
    "task": r"委派|子任务|子智能体|并行|subagent|delegate|\btask\b",
}

#: 模型按提示用反引号点名场景工具；只有显式点名才补入，普通正文不触发。
_NAMED_TOOL = re.compile(r"`([a-z][a-z0-9_]*)`")
_TOOL_HINT_HEADER = (
    "## Tools on request\n"
    "To use a tool below, mention its exact name in backticks in your reply. "
    "It becomes available on your next turn.\n"
)


def _tool_hint(definitions) -> str:
    """List requestable scenario tools without their schemas."""
    lines = [f'- `{d.name}`: {d.description}' for d in sorted(definitions, key=lambda d: d.name)]
    return _TOOL_HINT_HEADER + '\n'.join(lines) if lines else ''


def project_public(originals):
    """只公开有效选择器和对应参数。schedule_manage 的 action 保留给业务。"""
    projected = []
    for name, actions in ACTIONS.items():
        allowed = {key: originals[op] for key, op in actions.items() if op in originals}
        drafts = name in ("read", "write", "edit") and "manage_skill" in originals
        if drafts:
            allowed["draft"] = originals["manage_skill"]
        if name == "skill" and "manage_skill" in originals:
            allowed.update({key: originals[op] for key, op in SKILL_AUTHORING.items() if op in originals})
        if not allowed:
            continue
        item = max(allowed.values(), key=lambda d: (d.side_effects, d.requires_approval))
        if len(actions) == 1 and not drafts:
            projected.append(replace(item, name=name, description=purpose(name, allowed),
                                     parameters=annotate(name, item.parameters, allowed)))
            continue
        selector = "mode" if name in ("schedule", "shell", "read") else "action"
        props = {k: v for mode, d in allowed.items() if mode != "draft" and d.name != "manage_skill"
                 for k, v in d.parameters["properties"].items()}
        if name == "skill" and "create" in allowed:
            props.update(
                name=allowed["create"].parameters["properties"]["name"],
                description={"type": "string", "minLength": 1, "maxLength": 1024,
                             "description": "When to use this skill. Keep it to one sentence."},
                instructions={"type": "string", "minLength": 1, "maxLength": 64000,
                              "description": "Markdown steps, inputs and expected output. Omit YAML frontmatter."},
            )
        if "skill_script" in allowed or "skill_file" in allowed:
            props["root"] = {"type": "string", "description": "Version handle from skill load, replaces name."}
        if "skill_script" in allowed:
            props["path"] = {"type": "string", "description": "Relative script path, replaces script."}
        if drafts:
            for field in {"read": ["path"], "write": ["path", "content"], "edit": ["path", "old", "new"]}[name]:
                props.setdefault(field, {"type": "string"})
        if name in ("write", "edit"):
            required = ["path", "content"] if name == "write" else ["path", "old", "new"]
        else:
            special = {"draft": ["path"]}
            if name == "skill":
                special.update(create=["name", "description", "instructions"], edit=["name"])
            signatures = [f"{key}({', '.join(special.get(key, d.parameters.get('required', [])))})"
                          for key, d in allowed.items()]
            props[selector] = {"type": "string", "enum": list(allowed),
                               "description": "Required arguments by operation: " + ", ".join(signatures)}
            required = [selector]
        schema = {"type": "object", "properties": props, "required": required, "additionalProperties": False}
        projected.append(replace(item, name=name, description=purpose(name, allowed),
                                 parameters=annotate(name, schema, allowed)))
    projected_names = {d.name for d in projected}
    projected.extend(d for n, d in originals.items() if n not in BUILTIN_TOOL_NAMES and n not in projected_names)
    return tuple(projected)


class PublicGateway(AuthorizedToolGateway):
    """冻结候选版本。执行前再次检查原操作权限，隐藏的旧名不能直接调用。"""

    #: 本轮可由模型点名的场景工具，仅用于补入已授权的候选。
    scenario_tools: frozenset[str] = frozenset()
    #: 本轮随请求发送的“可点名场景工具”提示；空字符串表示不注入。
    turn_hint = ''

    selection_strategy = 'dynamic'

    async def definitions(self):
        self._canonical_offers = {}
        self.originals = {d.name: d for d in await self._offered()}
        public = project_public(self.originals)
        self._projection = (self.originals, public)
        self._activated = set()
        self.frozen_catalog = (*public, *sorted(self.originals.values(), key=lambda d: d.name))
        self.visible = {d.name for d in public}
        return public

    async def select_turn(self, definitions, state, history):
        """用户请求、技能依赖和模型点名只用于选择场景，不产生新授权。"""
        query = next((str(m.content) for m in reversed(history)
                      if m.role == "user" and not getattr(m, "context_source", None)
                      and "not a new user request]" not in str(m.content).split("\n", 1)[0]), "")
        live = {d.name: d for d in await self._offered() if d.name in self.originals}
        required = set(state.get("skill_operations", []))
        requested = set(state.get("requested_tools", ()))
        previous, projected = getattr(self, '_projection', ({}, ()))
        if tuple(previous.items()) != tuple(live.items()):
            projected = project_public(live)
            self._projection = (live, projected)
        self.scenario_tools = frozenset(d.name for d in projected if d.name in SIGNALS)
        selected = []
        for d in projected:
            if self.selection_strategy == 'stable' or (
                    self.selection_strategy == 'sticky' and d.name in getattr(self, '_activated', ())):
                selected.append(d)
                continue
            if d.name in SIGNALS and not (re.search(SIGNALS[d.name], query, re.I)
                    or required.intersection(ACTIONS[d.name].values())
                    or d.name in requested
                    or d.name == "knowledge" and state.get("knowledge_selected")):
                continue
            if d.group == "mcp" and "mcp" not in query.lower() and not any(
                    word in d.name.lower() for word in re.findall(r"[a-z0-9]{3,}", query.lower())):
                continue
            selected.append(d)
        self.visible = {d.name for d in selected}
        pending = self.scenario_tools - self.visible
        self.turn_hint = _tool_hint(d for d in projected if d.name in pending)
        self._activated = self.visible.copy()
        self.can_manage_draft = "manage_skill" in live
        self.can_save_draft = "manage_skill" in live and "save_skill" in live
        return tuple(selected)

    def request_tools(self, text: str, state: dict) -> tuple[str, ...]:
        """Record scenario tools the model named in backticks; return those newly made available."""
        named = {name for name in _NAMED_TOOL.findall(text or '')
                 if name in self.scenario_tools and name not in getattr(self, 'visible', ())}
        previous = set(state.get('requested_tools', ()))
        granted = tuple(sorted(named - previous))
        if granted:
            state['requested_tools'] = sorted(previous | named)
        return granted

    def target(self, call):
        """返回规范调用，审批和调度均绑定到具体子操作。"""
        if call.name not in self.visible:
            return None
        if call.name in self.originals and call.name not in BUILTIN_TOOL_NAMES:
            return call
        actions = ACTIONS.get(call.name)
        if not actions:
            return call if call.name in self.originals else None
        if len(actions) == 1 and call.name not in ("write", "edit"):
            return replace(call, name=next(iter(actions.values())))
        try:
            args = json.loads(call.arguments)
            if not isinstance(args, dict):
                return None
            selector = "mode" if call.name in ("schedule", "shell", "read") else "action"
            mode = "file" if call.name in ("write", "edit") else args.pop(selector)
            path = args.get("path", "")
            if call.name in ("read", "write", "edit") and isinstance(path, str) and path.startswith("/workspace/skill-drafts/"):
                # 有真实沙箱文件工具时直接读写工作区文件，由 RunServices 在 manage_skill / save_skill 时同步；
                # 仅开启 skill 创作（未开文件工具）或显式 read(mode="draft") 时，转发给 manage_skill。
                has_sandbox_file = (
                    actions.get(mode) in self.originals
                    and getattr(getattr(self, "services", None), "sandbox", None) is not None
                    and not (call.name == "read" and mode == "draft")
                )
                if not has_sandbox_file:
                    if "manage_skill" not in self.originals or (call.name == "read" and mode != "draft"):
                        return None
                    match = re.fullmatch(r"/workspace/skill-drafts/([a-z0-9-]+)/(.*)", path)
                    if not match or any(p in ("", ".", "..") for p in match[2].split("/")) or "\\" in path:
                        return None
                    name, file = match.groups()
                    args.pop("path")
                    if call.name == "read" and not args:
                        args = dict(action="view", name=name, path=file)
                    elif call.name == "edit" and set(args) == {"old", "new"}:
                        args = dict(action="patch", name=name, path=file, old_string=args["old"], new_string=args["new"])
                    elif call.name == "write" and set(args) == {"content"}:
                        if file == "SKILL.md":
                            if not re.search(r"(?m)^name: *" + re.escape(name) + r" *$", args["content"]):
                                return None
                            args = dict(action="sync", name=name, skill_md=args["content"])
                        else:
                            args = dict(action="write_file", name=name, path=file, content=args["content"])
                    else:
                        return None
                    return replace(call, name="manage_skill", arguments=json.dumps(args, ensure_ascii=False))
            if call.name == "skill" and mode in ("create", "edit"):
                if "manage_skill" not in self.originals or not getattr(self, "can_manage_draft", True):
                    return None
                name = args.get("name")
                if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
                    return None
                if mode == "edit" and set(args) == {"name"}:
                    args = {"action": "view", "name": name}
                elif mode == "create" and set(args) == {"name", "description", "instructions"}:
                    if not all(isinstance(value, str) and value.strip() for value in args.values()):
                        return None
                    if len(args["description"]) > 1024:
                        return None
                    # 用带引号的 YAML 标量保存说明，换行不能注入额外的权限声明。
                    description = json.dumps(args["description"], ensure_ascii=False)
                    text = f"---\nname: {name}\ndescription: {description}\n---\n{args['instructions']}"
                    args = {"action": "create", "skill_md": text}
                else:
                    return None
                return replace(call, name="manage_skill", arguments=json.dumps(args, ensure_ascii=False))
            if call.name == "skill" and mode == "save":
                if (not {"manage_skill", "save_skill"} <= self.originals.keys()
                        or not getattr(self, "can_save_draft", True) or set(args) != {"name"}):
                    return None
                return replace(call, name="save_skill", arguments=json.dumps(args, ensure_ascii=False))
            name = actions[mode]
            if name in ("read_skill_file", "run_skill") and "root" in args:
                if "name" in args:
                    return None
                root = args.pop("root")
                roots = (getattr(self.services, "run_state", None) or {}).get("skill_roots", {})
                args["name"] = next((key for key, version in roots.items() if version == root), None)
                if not args["name"]:
                    return None
            if name == "run_skill" and "path" in args and "script" not in args:
                args["script"] = args.pop("path")
            if name not in self.originals:
                return None
            return replace(call, name=name, arguments=json.dumps(args, ensure_ascii=False))
        except (KeyError, TypeError, ValueError, RecursionError):
            return None

    def may_suspend(self, call):
        target = call if call.name in self.originals else self.target(call)
        return bool(target and super().may_suspend(target))

    def scheduling_target(self, call):
        target = self.target(call)
        return (target, self.originals[target.name]) if target else None

    async def execute(self, call, cancellation):
        target = self.target(call)
        if target is None:
            if call.name not in BUILTIN_TOOL_NAMES and call.name not in ACTIONS:
                if call.name not in self.bindings:
                    return await super().execute(call, cancellation)
                tool = self.registry.get(call.name, self.bindings[call.name])
                if tool and tool.definition.capability != "python_function":
                    return await super().execute(call, cancellation)
            return ToolResult("invalid_arguments", error_code="invalid_arguments")
        return await super().execute(target, cancellation)

"""向受控的 Codex 线程提供平台个人技能草稿与版本操作。"""
from __future__ import annotations

import json
from dataclasses import replace
from uuid import UUID

from nexus_core.runtime import RuntimeFault, ToolCall
from nexus_core.runtime.context import context_digest
from nexus_platform.errors import PlatformError
from nexus_platform.runs.codex_skills import SkillOperation
from nexus_tools.arguments import describe_errors
from nexus_tools.builtins.skills import skills_tools


class CodexSkillHandler:
    """只接受已绑定的动态工具。CLI 没有 Native 草稿挂载，所有编辑均通过服务完成。"""

    def __init__(self, store, names: set[str]):
        self.store = store
        descriptions = {
            "manage_skill": "Manage a private Nexus skill draft. Create with skill_md (YAML name and description, then Markdown). View before editing. Use tool actions only, never shell files. Drafts are not live until saved.",
            "save_skill": "Request user approval to save a scanned Nexus skill draft as a private version.",
            "rollback_skill": "Request user approval to restore a previous private Nexus skill version.",
        }
        self.definitions = {
            t.definition.name: replace(t.definition, description=descriptions[t.definition.name],
                                       requires_approval=True)
            for t in skills_tools() if t.definition.name in names and t.definition.name in descriptions
        }
        self.replies = {}

    async def __call__(self, params, bridge, token):
        """逐次审批并调用现有平台事务。相同回调返回原结果，异常不回显内部信息。"""
        tool, args = params["tool"], params.get("arguments")
        key = context_digest([params["threadId"], params["turnId"], params["callId"]])
        signature = context_digest([tool, args])

        def response(ok, text):
            return {"success": ok, "contentItems": [{"type": "inputText", "text": text}]}

        if key in self.replies:
            previous, result = self.replies[key]
            return result if previous == signature else response(False, "tool_not_allowed")
        if tool not in self.definitions or bridge.tool_access == "read_only" or not isinstance(args, dict):
            return response(False, "tool_not_allowed")
        invalid = describe_errors(self.definitions[tool].parameters, args)
        if invalid:
            return response(False, invalid)
        try:
            token.check()
            binding = await self.store.authorize(tool, "v1")
            operation = SkillOperation(key, tool, args, UUID(binding))
            digest, result = await operation.prepare(self.store)
            if result is None:
                operation = replace(operation, digest=digest)
                call = ToolCall("codex_skill_" + key, tool, json.dumps(
                    {**args, "snapshot_digest": digest}, ensure_ascii=False))
                decision = await bridge.await_decision(call, reason="policy", risk="destructive", rules=[], token=token)
                if decision != "approved":
                    reply = response(False, "tool_approval_rejected")
                    self.replies[key] = signature, reply
                    return reply
                token.check()
                if tool == "manage_skill":
                    result = await self.store.skill_manage(args["action"], args, operation=operation)
                elif tool == "save_skill":
                    result = await self.store.skill_save(args["name"], operation=operation)
                else:
                    result = await self.store.skill_rollback(args["name"], args["version"], operation=operation)
            public = {k: v for k, v in result.items() if not k.startswith("_")}
            reply = response(True, json.dumps(public, ensure_ascii=False, default=str))
        except (RuntimeFault, PlatformError) as exc:
            if exc.code in ("cancelled", "interrupted"):
                raise
            reply = response(False, exc.code)
        self.replies[key] = signature, reply
        return reply

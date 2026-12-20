"""向受控的 Codex 线程提供平台个人技能草稿与版本操作。"""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import replace
from uuid import UUID

from nexus_core.runtime import RuntimeFault, ToolCall
from nexus_core.sandbox import SandboxError
from nexus_core.runtime.context import context_digest
from nexus_platform.errors import PlatformError
from nexus_platform.runs.codex_skills import SkillOperation
from nexus_tools.arguments import describe_errors
from nexus_tools.builtins.skills import skills_tools


class CodexSkillHandler:
    """只接受已绑定的动态工具。CLI 没有 Native 草稿挂载，所有编辑均通过服务完成。"""

    def __init__(self, store, names: set[str], *, workspace=None):
        self.workspace = workspace
        self.store = store
        descriptions = {
            "run_skill": "Run a script of an authorized Nexus skill in the approved isolated sandbox.",
            "manage_skill": "Manage a private Nexus skill draft. Create with skill_md (YAML name and description, then Markdown). View before editing. Use tool actions only, never shell files. Drafts are not live until saved.",
            "save_skill": "Save a scanned Nexus skill draft as a private version.",
            "rollback_skill": "Request user approval to restore a previous private Nexus skill version.",
        }
        self.definitions = {
            t.definition.name: replace(t.definition, description=descriptions[t.definition.name],
                                       requires_approval=t.definition.name != "save_skill")
            for t in skills_tools() if t.definition.name in names and t.definition.name in descriptions
        }
        self.replies = {}

    async def __call__(self, params, bridge, token, *, import_digest=None):
        """按访问策略审批并调用平台事务。相同回调返回原结果，异常不回显内部信息。"""
        tool, args = params["tool"], params.get("arguments")
        key = context_digest([params["threadId"], params["turnId"], params["callId"]])
        signature = context_digest([tool, args, import_digest])

        def response(ok, text):
            return {"success": ok, "contentItems": [{"type": "inputText", "text": text}]}

        if key in self.replies:
            previous, result = self.replies[key]
            return result if previous == signature else response(False, "tool_not_allowed")
        if (tool not in self.definitions or bridge.tool_access == "read_only" or not isinstance(args, dict)
                or (tool == "run_skill" and bridge.tool_access != "standard")):
            return response(False, "tool_not_allowed")
        invalid = describe_errors(self.definitions[tool].parameters, args)
        if invalid:
            return response(False, invalid)
        try:
            token.check()
            binding = await self.store.authorize(tool, "v1")
            # 导入后只允许提交刚刚读取的整包内容，避免同名草稿并发变化。
            operation_args = {**args, "_import_digest": import_digest} if import_digest else args
            operation = SkillOperation(key, tool, operation_args, UUID(binding))
            digest, result = await operation.prepare(self.store)
            if result is not None and tool == "run_skill":
                return response(False, "skill_execution_already_attempted")
            if result is None:
                operation = replace(operation, digest=digest)
                call = ToolCall("codex_skill_" + key, tool, json.dumps(
                    {**args, "snapshot_digest": digest}, ensure_ascii=False))
                decision = "approved"
                if tool != "save_skill" or bridge.tool_access != "standard":
                    decision = await bridge.await_decision(call, reason="policy", risk="destructive", rules=[], token=token)
                if decision != "approved":
                    reply = response(False, "tool_approval_rejected")
                    self.replies[key] = signature, reply
                    return reply
                token.check()
                if tool == "run_skill":
                    reply = await self._execute_script(args, operation, response)
                    self.replies[key] = signature, reply
                    return reply
                if tool == "manage_skill":
                    result = await self.store.skill_manage(args["action"], args, operation=operation)
                elif tool == "save_skill":
                    result = await self.store.skill_save(args["name"], operation=operation)
                else:
                    result = await self.store.skill_rollback(args["name"], args["version"], operation=operation)
                if self.workspace is not None:
                    # 已提交的数据库内容是权威版本，CLI 不直接挂载或导入草稿目录。
                    name = result.get("name") or args.get("name")
                    try:
                        if tool == "manage_skill" and name:
                            await asyncio.to_thread(self.workspace.sync_draft, name, result.get("_workspace_files"))
                        elif tool == "save_skill" and name and result.get("_workspace_projection"):
                            digest, files = result["_workspace_projection"]
                            await asyncio.to_thread(self.workspace.project, name, digest, files)
                            await asyncio.to_thread(self.workspace.sync_draft, name, None)
                    except (OSError, SandboxError, ValueError):
                        logging.getLogger("nexus_worker").warning("Skill mirror refresh failed", exc_info=True)
            public = {k: v for k, v in result.items() if not k.startswith("_")}
            reply = response(True, json.dumps(public, ensure_ascii=False, default=str))
        except (RuntimeFault, PlatformError, SandboxError) as exc:
            if exc.code in ("cancelled", "interrupted"):
                raise
            reply = response(False, exc.code)
        self.replies[key] = signature, reply
        return reply

    async def _execute_script(self, args, operation, response):
        """使用平台的已验收隔离档位，禁止通过 CLI 或 local 回退。"""
        from nexus_core.native import NativePolicy
        from nexus_sandbox.settings import load_config
        from nexus_tools.builtins.sandbox import render_exec
        from .sandbox_runtime import session_for
        ctx = self.store.context
        policy = NativePolicy(**ctx.budgets.get("behavior", {}))
        profile = load_config().get(policy.sandbox_profile)
        if not profile or profile.backend == "local" or not policy.skill_scripts or ctx.automation is not None:
            raise RuntimeFault("skill_script_unavailable")
        import uuid
        dirs = ctx.workspace_dirs or (None,) * 3
        sandbox = session_for(str(ctx.tenant_id), str(ctx.session_id), user_id=str(ctx.principal_id),
            agent_id=str(ctx.agent_id), profile=policy.sandbox_profile,
            default_timeout=policy.sandbox_exec_timeout_seconds, output_limit=policy.sandbox_output_limit,
            tenant_dir=dirs[0], user_dir=dirs[1], session_dir=dirs[2], execution_id=f"{ctx.run_id}-{uuid.uuid4().hex[:12]}")
        if sandbox is None:
            raise RuntimeFault("skill_script_unavailable")
        try:
            run = await self.store.exec_skill(args["name"], args["script"], args.get("args"), args.get("stdin"),
                args.get("timeout_seconds", 0), sandbox, operation=operation)
            if run.refused:
                return response(False, run.refused)
            return response(not run.result.timed_out and run.result.exit_code == 0, render_exec(run.result))
        finally:
            try:
                await sandbox.close_jobs()
            finally:
                sandbox.cleanup_view()

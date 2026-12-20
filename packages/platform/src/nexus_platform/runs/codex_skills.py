"""Codex 动态技能回调的事务边界。令牌只读接口无法调用这里的写操作。"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select

from nexus_core.runtime import RuntimeFault
from nexus_core.runtime.context import context_digest
from nexus_platform.authz.resources import authorize_resource
from nexus_platform.persistence.models import (
    NativeRunStateRecord, ResourceBindingRecord, SkillDraftRecord, SkillRecord,
)
from nexus_platform.persistence.unit_of_work import SqlAlchemyUnitOfWork
from .context_access import require_context_access
from .dbexec import run_db


@dataclass(frozen=True)
class SkillOperation:
    """幂等标识来自当前 Run 的 CLI 调用，摘要覆盖操作参数、草稿和生效版本。"""

    key: str
    tool: str
    arguments: dict
    binding: UUID
    digest: str = ""

    def _check(self, db, run, prepared=None) -> str:
        if run.cancel_requested_at:
            raise RuntimeFault("cancelled")
        require_context_access(db, run)
        agent = UUID(run.config_snapshot["agent_id"])
        row = db.get(ResourceBindingRecord, self.binding)
        if (not row or row.agent_id != agent or row.kind != "tool" or row.resource_id != self.tool
                or (row.binding_config or {}).get("enabled") is False):
            raise RuntimeFault("tool_authorization_denied")
        authorize_resource(db, run.tenant_id, "tool", self.tool, source_tenant_id=row.source_tenant_id,
                           resource_version_id=row.resource_version_id, permission="use")
        name = self.arguments.get("name")
        if self.tool == "run_skill":
            from nexus_platform.skills.service import prepare_exec
            script = prepared or prepare_exec(db, run.tenant_id, agent, name, self.arguments["script"],
                                              user_id=run.principal_id)
            # 同名私有技能不能借用另一个已确认版本的脚本授权。审批前和实际执行前各核对一次。
            grant = db.scalar(select(ResourceBindingRecord).where(
                ResourceBindingRecord.agent_id == agent, ResourceBindingRecord.kind == "skill",
                ResourceBindingRecord.resource_version_id == str(script.version_id)))
            if not grant or (grant.binding_config or {}).get("enabled") is False:
                raise RuntimeFault("tool_authorization_denied")
            authorize_resource(db, run.tenant_id, "skill", grant.resource_id, source_tenant_id=grant.source_tenant_id,
                               resource_version_id=grant.resource_version_id, permission="use")
            return context_digest([self.tool, self.arguments, str(self.binding), script.version_id, script.content_hash])
        draft = skill = None
        if name:
            from nexus_platform.skills.private import draft_id
            db.info["skill_draft_session"] = run.session_id
            draft = db.get(SkillDraftRecord, (run.tenant_id, agent, run.principal_id, name, draft_id(db, name)),
                           with_for_update=True)
            skill = db.scalar(select(SkillRecord).where(
                SkillRecord.tenant_id == run.tenant_id, SkillRecord.agent_id == agent,
                SkillRecord.owner_user_id == run.principal_id, SkillRecord.name == name).with_for_update())
        expected = self.arguments.get("_import_digest")
        if expected and draft and context_digest([draft.skill_md, draft.files]) != expected:
            raise RuntimeFault("skill_base_changed")
        return context_digest([self.tool, self.arguments, str(self.binding),
                               [draft.base_hash, draft.skill_md, draft.files] if draft else None,
                               str(skill.current_version_id) if skill else None])

    async def prepare(self, store) -> tuple[str, dict | None]:
        """在等待用户前读取快照，已提交的调用只返回原回执，不再次执行。"""
        def read():
            with SqlAlchemyUnitOfWork(store.factory) as work:
                db = work.session
                run = store._context_write_run(db)
                digest = self._check(db, run)
                state = db.get(NativeRunStateRecord, run.id)
                if state is None:
                    raise RuntimeFault("interrupted")
                prior = (state.progress or {}).get("codex_receipts", {}).get(self.key)
                if prior and prior["request"] != context_digest([self.tool, self.arguments]):
                    raise RuntimeFault("tool_authorization_denied")
                return digest, prior["result"] if prior else None
        return await run_db(read)

    def verify(self, db, run, prepared=None) -> None:
        """在技能写事务内持锁复核，禁止审批后更换内容或重放。"""
        state = db.get(NativeRunStateRecord, run.id)
        if state is None or self.key in (state.progress or {}).get("codex_receipts", {}) or self._check(db, run, prepared) != self.digest:
            raise RuntimeFault("tool_authorization_denied")

    def record(self, db, run, result: dict) -> None:
        """回执和业务变更同事务提交，不复制技能正文、文件或工作区投影。"""
        state = db.get(NativeRunStateRecord, run.id)
        saved = dict((state.progress or {}).get("codex_receipts", {}))
        summary = {k: result[k] for k in ("name", "skill", "version", "build_state", "unchanged") if k in result}
        saved[self.key] = {"request": context_digest([self.tool, self.arguments]), "result": summary}
        state.progress = {**(state.progress or {}), "codex_receipts": saved}

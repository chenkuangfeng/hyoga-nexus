"""Codex 线程同步凭据。仅记录摘要和已完成位置，不持久化请求正文。"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_core.runtime.context import context_digest
from nexus_platform.persistence.models import MessageRecord, RunRecord
from nexus_platform.sessions.codex_bindings import get_codex_binding
from .context import ExecutionContext


def signature(db: Session, context: ExecutionContext, *, completed: bool) -> dict:
    """绑定已授权来源与配置。跨分支沿用原消息标识，忽略启动失败且没有回复的请求。"""
    run = db.get(RunRecord, context.run_id)
    # authorized_at 与当轮 file_refs 随单次提交变化，不改变会话级策略，不应触发线程重建。
    config = {k: v for k, v in run.config_snapshot.items() if k not in ("authorized_at", "file_refs")}
    # 角色提示词、语言和知识库名称只改变基础指令，可以随 thread/resume 覆盖；
    # memory:recall 是按当轮 query 动态召回的用户侧参考块，每轮随输入附带，不构成重建条件；
    # 若曾注入的记忆被归档或撤销，下方 sources（histories_allowed）仍会触发安全重建。
    prompt_sources = {"agent", "channel", "knowledge"}
    per_turn_keys = {"memory:recall"}
    scope = context_digest([context.codex_policy_digest, config, context.provider, context.model_name, context.handoff_id,
                            [(b.key, b.digest, b.trust) for b in context.context_blocks
                             if b.source not in prompt_sources and b.key not in per_turn_keys]])
    visible = {m.source_id for m in context.messages if m.source_id}
    rows = db.execute(select(MessageRecord.id, MessageRecord.sequence, MessageRecord.run_id,
                             MessageRecord.role, RunRecord.status).outerjoin(
        RunRecord, RunRecord.id == MessageRecord.run_id).where(
        MessageRecord.session_id == context.session_id).order_by(MessageRecord.sequence)).all()
    # 分支消息没有本地 Run。仅在分支读取原始标识，避免普通会话读取工具正文。
    origins = {}
    if any(row.run_id is None for row in rows):
        origins = {key: meta.get("source_message_id") for key, meta in db.execute(
            select(MessageRecord.id, MessageRecord.runtime_metadata).where(
                MessageRecord.session_id == context.session_id, MessageRecord.run_id.is_(None)))}
    replies = {row.run_id for row in rows if row.role != "user"}
    ids = []
    sequence = 0
    for row in rows:
        if row.run_id == context.run_id:
            if not completed:
                continue
        elif str(row.id) not in visible:
            continue
        elif row.status == "failed" and row.run_id not in replies:
            continue
        ids.append(origins.get(row.id) or str(row.id))
        sequence = row.sequence
    return {"scope": scope, "sources": context_digest(ids), "sequence": sequence}


def reusable(db: Session, context: ExecutionContext, caps: dict) -> bool:
    """缺失确认、权限或历史变化、父线程已推进时均从授权快照重建。"""
    confirmed = caps.get("confirmed")
    if not confirmed or confirmed != signature(db, context, completed=False):
        return False
    if caps.get("pending_fork_from_thread_id"):
        from uuid import UUID
        source = get_codex_binding(db, UUID(caps["source_session_id"]))
        return bool(source and source.external_session_id == caps["pending_fork_from_thread_id"]
                    and source.recovery_capabilities.get("confirmed") == confirmed)
    return True

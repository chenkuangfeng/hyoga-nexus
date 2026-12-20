"""项目约定由用户确认，Native 只加载参考文本，Codex 默认模式交给 CLI 发现。"""
import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

from nexus_core.runtime import RuntimeFault, ToolCall
from nexus_core.runtime.context import context_digest
from nexus_sandbox.paths import open_regular


def read_rules(root: Path, cwd: Path) -> dict[str, str]:
    """从根到工作目录逐层选择首个非空文件，拒绝越界、链接、非法编码及超限内容。"""
    result = {}
    remaining = 32768
    try:
        if root.resolve() != root or cwd.resolve() != cwd:
            raise ValueError
        parts = cwd.relative_to(root).parts
        for depth in range(len(parts) + 1):
            for name in ("AGENTS.override.md", "AGENTS.md"):
                path = root.joinpath(*parts[:depth], name)
                if path.is_symlink():
                    raise ValueError
                if not path.exists():
                    continue
                if not path.is_file() or path.stat().st_nlink != 1:
                    raise ValueError
                with os.fdopen(open_regular(path), "rb") as stream:
                    data = stream.read(remaining + 1)
                if len(data) > remaining:
                    raise ValueError
                text = data.decode("utf-8")
                if text.strip():
                    result[path.relative_to(root).as_posix()] = text
                    remaining -= len(data)
                    break
        return result
    except (OSError, ValueError, RuntimeError) as exc:
        raise RuntimeFault("runtime_capability_unavailable", details={"reason": "invalid_project_rules"}) from exc


async def confirmed_rules(store, token, root: Path) -> dict[str, str]:
    """按当前用户及空间确认内容，等待期间文件变化时拒绝继续。"""
    rules = await asyncio.to_thread(read_rules, root, root)
    if not rules:
        return {}
    digest = context_digest(rules)
    if not await store.project_rules_approved(digest):
        if store.context.automation is not None:
            raise RuntimeFault("runtime_capability_unavailable", details={"reason": "unconfirmed_project_rules"})
        call = ToolCall("project_rules_" + uuid4().hex, "确认工作区项目规范", json.dumps({
            "生效范围": "当前空间内本人的 Native 和 Codex 默认会话，仅限以下内容",
            "文件": rules, "digest": digest,
        }, ensure_ascii=False))
        approval = await store.begin_inline_approval(call, reason="guard", risk="write")
        while True:
            token.check()
            decision = await store.poll_inline_approval(approval)
            if decision is not None:
                break
            await store.wait_for_signal_async(0.5)
        if decision != "approved" or await asyncio.to_thread(read_rules, root, root) != rules:
            raise RuntimeFault("runtime_capability_unavailable", details={"reason": "unconfirmed_project_rules"})
    return rules

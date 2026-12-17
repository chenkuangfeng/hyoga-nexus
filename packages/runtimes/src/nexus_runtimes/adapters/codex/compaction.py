"""投影 Codex 原生压缩通知，不运行平台摘要或修改平台历史。"""
from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from .adapter import CodexDurableStorePort


class CodexCompaction:
    """按线程内的 item ID 关联开始和完成。缺失完成时只报告中断。"""

    def __init__(self, store: CodexDurableStorePort, turn: int) -> None:
        self.store = store
        self.turn = turn
        self.pending: dict[str, str] = {}
        self.done: set[str] = set()

    async def observe(self, item_id: str, *, completed: bool, tokens: int) -> None:
        """生成与 Native 相同的事件和轨迹，协议未提供的前后用量留空。"""
        if not item_id or item_id in self.done:
            return
        if item_id not in self.pending:
            metadata = {"phase": "model", "runtime": "codex"}
            operation = str(uuid4())
            if hasattr(self.store, "start_trajectory_record"):
                operation = await self.store.start_trajectory_record(
                    self.turn, 1, 0, {"compaction": metadata}, purpose="context_compaction")
            self.pending[item_id] = operation
            await self.store.emit("context.compaction.started", {
                **metadata, "operation_id": operation, "turn": self.turn})
        if completed:
            await self._finish(item_id, tokens, None)

    async def interrupt(self, tokens: int) -> None:
        """进程退出或 Turn 结束仍未收到完成通知时关闭待处理轨迹。"""
        for item_id in tuple(self.pending):
            await self._finish(item_id, tokens, "interrupted")

    async def _finish(self, item_id: str, tokens: int, error: str | None) -> None:
        operation = self.pending.pop(item_id)
        self.done.add(item_id)
        status = "failed" if error else "completed"
        metadata = {"phase": "model", "runtime": "codex"}
        if hasattr(self.store, "finish_trajectory_record"):
            await self.store.finish_trajectory_record(operation, {"compaction": metadata}, {}, tokens, status, error)
        await self.store.emit("context.compaction.finished", {
            **metadata, "operation_id": operation, "turn": self.turn, "status": status, "error_code": error})

"""单事件循环内的 Codex 通知缓冲。RPC 响应绕过该队列，不被慢消费者阻塞。"""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from time import monotonic
from typing import Any

from .projector import REASONING_DELTA_METHODS, TEXT_DELTA_METHODS, TOOL_OUTPUT_DELTA_METHODS

_WINDOWS = {
    **dict.fromkeys(TEXT_DELTA_METHODS, 0.04),
    **dict.fromkeys(REASONING_DELTA_METHODS, 0.08),
    **dict.fromkeys(TOOL_OUTPUT_DELTA_METHODS, 0.15),
}


@dataclass(frozen=True)
class AppServerWireEvent:
    """一条通知、反向请求或流结束标记。"""

    kind: str
    payload: dict[str, Any]


@dataclass
class _Batch:
    event: AppServerWireEvent
    size: int
    expires: float


class WireBuffer:
    """只合并相邻同源增量。首条可立即读取，不为凑批延迟首字。

    以原始字节和批次数双重限制待消费数据，为控制事件保留独立余量。
    超限时返回 False，由读取器关闭当前流并通知消费者，绝不静默丢弃后继续。
    """

    def __init__(self, *, capacity: int = 2048, byte_limit: int = 32 * 1024 * 1024) -> None:
        self._items: deque[_Batch] = deque()
        self._capacity = capacity
        self._byte_limit = byte_limit
        self._bytes = 0
        self.ready = asyncio.Event()
        self.overflowed = False
        self.peak_bytes = 0
        self.peak_batches = 0
        self.merged = 0

    def qsize(self) -> int:
        return len(self._items)

    def offer(self, event: AppServerWireEvent, size: int) -> bool:
        """按 FIFO 写入，size 为收到的 UTF-8 行长度，EOF 始终能入队。"""
        method = event.payload.get("method")
        window = _WINDOWS.get(method) if event.kind == "notification" else None
        now = monotonic()
        if event.kind != "eof":
            reserve = 0 if window else 32
            extra_bytes = 0 if window else 1024 * 1024
            if self._bytes + size > self._byte_limit + extra_bytes:
                self.overflowed = True
                return False
            if window and self._items and self._merge(event, size, now):
                self.merged += 1
            elif len(self._items) >= self._capacity + reserve:
                self.overflowed = True
                return False
            else:
                self._items.append(_Batch(event, size, now + (window or 0)))
        else:
            self._items.append(_Batch(event, 0, now))
            size = 0
        self._bytes += size
        self.peak_bytes = max(self.peak_bytes, self._bytes)
        self.peak_batches = max(self.peak_batches, len(self._items))
        self.ready.set()
        return True

    def _merge(self, event: AppServerWireEvent, size: int, now: float) -> bool:
        previous = self._items[-1]
        if previous.expires <= now or previous.size + size > 65536:
            return False
        if previous.event.payload.get("method") != event.payload.get("method"):
            return False
        old = previous.event.payload.get("params")
        new = event.payload.get("params")
        if not isinstance(old, dict) or not isinstance(new, dict):
            return False
        if not isinstance(old.get("delta"), str) or not isinstance(new.get("delta"), str):
            return False
        # 比较所有非文本参数，避免跨线程、Turn、工具或推理段拼接。
        if old.keys() != new.keys() or any(old[k] != new[k] for k in old if k != "delta"):
            return False
        previous.event = AppServerWireEvent("notification", {
            **previous.event.payload, "params": {**old, "delta": old["delta"] + new["delta"]},
        })
        previous.size += size
        return True

    def get_nowait(self) -> AppServerWireEvent:
        """消费一个已合并批次。无待处理事件时抛出 asyncio.QueueEmpty。"""
        if not self._items:
            raise asyncio.QueueEmpty
        batch = self._items.popleft()
        self._bytes -= batch.size
        if not self._items:
            self.ready.clear()
        return batch.event

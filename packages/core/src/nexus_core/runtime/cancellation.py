"""Vendor-neutral cancellation contracts; no SDK, database or platform imports."""
from __future__ import annotations
import asyncio
from typing import Awaitable, Protocol, TypeVar

from .errors import RuntimeFault

T = TypeVar("T")


class CancellationTokenPort(Protocol):
    """Expose a cooperative cancellation signal to model and tool adapters."""
    async def wait(self) -> None: ...
    def check(self) -> None: ...


async def cancellable(operation: Awaitable[T], token: CancellationTokenPort) -> T:
    """等待操作或协作取消信号，退出时回收两项任务并传播原异常。"""
    task = asyncio.ensure_future(operation)
    cancelled = asyncio.create_task(token.wait())
    try:
        done, _ = await asyncio.wait((task, cancelled), return_when=asyncio.FIRST_COMPLETED)
        if cancelled in done:
            raise RuntimeFault('cancelled')
        return await task
    finally:
        for pending in (task, cancelled):
            if not pending.done():
                pending.cancel()
        await asyncio.gather(task, cancelled, return_exceptions=True)

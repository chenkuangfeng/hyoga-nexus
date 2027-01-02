"""单实例后台循环。每次调用独立连接，状态只描述当前进程。"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from . import jobs
from .config import Settings

logger = logging.getLogger(__name__)


def _tick(cfg: Settings, role: str) -> float:
    """在线程内完成一次事务或任务，返回下次轮询前等待的秒数。"""
    if role == "quant":
        from .selection.workflows.queue import tick as work_tick

        progressed = work_tick(cfg)
        from .quant.queue import tick

        return 1 if tick(cfg) or progressed else 5
    if role == "selection":
        from .selection.api import tick

        tick(cfg)
        return 60
    if role == "quality":
        from .collection.quality_plan import tick

        tick(cfg)
        return 60
    if role == "review":
        from .review.automatic import after_close

        after_close(cfg)
        return 60
    if role == "scheduler":
        from .collection.reliability import compact

        with cfg.db() as db:
            jobs.schedule(db)
        with cfg.db() as db:
            compact(db, cfg.job_detail_days)
        jobs.score_after_close(cfg)
        return 60
    return 0 if jobs.run_one(cfg) else 1


def quality_loop(cfg: Settings, role: str = "quality") -> None:
    """独立 scheduler 与合并服务共用相同的重试及互斥逻辑。"""
    asyncio.run(_poll(cfg, role, asyncio.Event(), {}))


async def _poll(cfg: Settings, role: str, stop: asyncio.Event, state: dict) -> None:
    """仅在事件循环写状态。错误不记录连接串或任务内容，失败事务由连接上下文回滚。"""
    while not stop.is_set():
        state.update(status="running", heartbeat=datetime.now(UTC).isoformat())
        try:
            delay = await asyncio.to_thread(_tick, cfg, role)
        except Exception as exc:  # noqa: BLE001 -- 后台边界隔离单次故障，不吞取消信号
            logger.warning("%s 轮询失败，5 秒后重试 (%s)", role, type(exc).__name__)
            state["status"] = "retrying"
            delay = 5
        else:
            state["status"] = "idle"
        state["heartbeat"] = datetime.now(UTC).isoformat()
        if delay:
            try:
                await asyncio.wait_for(stop.wait(), delay)
            except TimeoutError:
                pass


@asynccontextmanager
async def background(cfg: Settings, enabled: bool) -> AsyncIterator[dict]:
    """为每次 lifespan 新建循环。退出时唤醒休眠者，等待在途线程正常完成。"""
    stop = asyncio.Event()
    states = {"worker": [], "scheduler": []}
    async with asyncio.TaskGroup() as group:
        if enabled:
            if cfg.scheduler_enabled:
                group.create_task(_poll(cfg, "review", stop, {}), name="review")
                group.create_task(_poll(cfg, "quality", stop, {}), name="quality")
                group.create_task(_poll(cfg, "selection", stop, {}), name="selection")
            if cfg.worker_enabled:
                group.create_task(_poll(cfg, "quant", stop, {}), name="quant")
            counts = {
                "worker": cfg.worker_concurrency if cfg.worker_enabled else 0,
                "scheduler": int(cfg.scheduler_enabled),
            }
            for role, count in counts.items():
                for _ in range(count):
                    state = {"status": "starting", "heartbeat": None}
                    states[role].append(state)
                    group.create_task(_poll(cfg, role, stop, state), name=role)
        try:
            yield states
        finally:
            stop.set()

"""使用隔离库验证合并生命周期与纯 API 的兼容性。"""

from plan_data import run_dataset
import asyncio
import threading
import time

from fastapi.testclient import TestClient
from guanlan import background, jobs
from guanlan.api import create_app


def test_schedule_and_run(cfg, local_plan):
    cfg.worker_enabled = cfg.scheduler_enabled = True
    cfg.worker_concurrency = 1
    with cfg.db() as db:
        db.execute(
            "UPDATE collection_plan SET enabled=true,next_run_at=now() WHERE code='base'"
        )
    for _ in range(2):
        with TestClient(create_app(cfg, embedded=True)) as client:
            for _ in range(60):
                health = client.get("/health").json()["background"]
                with cfg.db() as db:
                    rows = db.execute("SELECT progress FROM job").fetchall()
                if (
                    rows == [{"progress": 100}]
                    and health["scheduler"][0]["status"] == "idle"
                ):
                    break
                time.sleep(0.05)
            else:
                raise AssertionError((health, rows))
            for role in ("worker", "scheduler"):
                assert len(health[role]) == 1 and health[role][0]["heartbeat"]


def test_disabled_and_split(cfg, local_plan):
    cfg.worker_enabled = cfg.scheduler_enabled = False
    with cfg.db() as db:
        run_dataset(db, "base/日历", "manual")
    with TestClient(create_app(cfg, embedded=True)) as client:
        assert client.get("/health").json()["background"] == {
            "worker": [],
            "scheduler": [],
        }
    with TestClient(create_app(cfg)) as client:
        assert client.get("/health").json() == {"status": "ok"}
    assert jobs.run_one(cfg)


def test_drain_and_retry(cfg, monkeypatch):
    cfg.worker_enabled = True
    cfg.worker_concurrency = 2
    cfg.scheduler_enabled = False
    started = threading.Barrier(3, timeout=4)
    release = threading.Event()
    finished = []

    def tick(*args):
        if args[1] == "quant":
            return 60
        started.wait()
        if not release.wait(4):
            raise RuntimeError
        finished.append(1)
        return 0

    async def exercise():
        monkeypatch.setattr(background, "_tick", tick)
        async with background.background(cfg, True) as states:
            await asyncio.to_thread(started.wait)
            assert len(states["worker"]) == 2 and not states["scheduler"]
            asyncio.get_running_loop().call_later(0.05, release.set)
        assert len(finished) == 2

        attempts = []

        def flaky(*args):
            if args[1] == "quant":
                return 60
            attempts.append(1)
            if len(attempts) == 1:
                raise RuntimeError
            return 60

        cfg.worker_concurrency = 1
        monkeypatch.setattr(background, "_tick", flaky)
        async with background.background(cfg, True) as states:
            async with asyncio.timeout(8):
                while states["worker"][0]["status"] != "retrying":
                    await asyncio.sleep(0.01)
                while states["worker"][0]["status"] != "idle":
                    await asyncio.sleep(0.05)
        assert len(attempts) == 2

    asyncio.run(exercise())

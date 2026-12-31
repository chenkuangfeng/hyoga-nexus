"""采集摘要与租约隔离，使用本地任务和可控时钟。"""

from guanlan import jobs, sync
from guanlan.collection import progress
from guanlan.collection.progress import DatasetProgress


def test_summary(monkeypatch):
    now = 0
    monkeypatch.setattr(progress, "monotonic", lambda: now)
    part = ("日线", "SH", ["SH.600519"], "SH.600519")
    tracker = DatasetProgress([part, part, part, part], 3, True, {"日线"})
    attempt = {"provider": "eastmoney", "error": "network_error"}
    tracker.begin(
        0, {"symbol": part[-1], "attempts": [attempt, {"provider": "tencent"}]}
    )
    current, history = tracker.snapshot("tencent")
    assert current["current"] == part[-1] and current["total"] == 3
    assert history["phase"] == "history" and history["total"] == 1
    now = 1
    tracker.begin(1, {"symbol": part[-1], "skipped": "covered", "attempts": []})
    assert tracker.snapshot(None) is None
    now = 2
    tracker.begin(
        2, {"symbol": part[-1], "attempts": [attempt], "error": "network_error"}
    )
    assert tracker.snapshot("eastmoney")[0]["skipped"] == 1
    tracker.finish()
    row = tracker.snapshot(None)[0]
    assert row["failed"] == row["success"] == row["skipped"] == 1
    assert row["seconds"] == 2 and "current" not in row
    assert row["issues"][0]["count"] == 2


def test_snapshot_lease(cfg, local_plan):
    with cfg.db() as db:
        jobs.run_schedule_now(db, "reference", "snapshot")
        first = jobs.claim(db)
        tracker = first["dataset_tracker"] = DatasetProgress(
            [("日历", "SH", [], None)], 1, False, set()
        )
        tracker.begin(0, {"symbol": "SH · 日历", "attempts": []})
        assert sync.heartbeat(db, first, 20)
    with cfg.db() as db:
        row = db.execute("SELECT dataset_progress FROM job").fetchone()[
            "dataset_progress"
        ][0]
        assert row["current"] == "SH · 日历" and row["unit"] == "批"
        db.execute("UPDATE job SET lease_until=now()-interval '1 minute'")
        second = jobs.claim(db)
        tracker.finish()
        assert not sync.heartbeat(db, first, 100)
        assert second["generation"] == 2
        assert (
            db.execute("SELECT dataset_progress FROM job").fetchone()[
                "dataset_progress"
            ]
            is None
        )


def test_recover_noncontiguous_units():
    """失败位置和同名指标的另一阶段均不得被已完成区间覆盖。"""
    parts = [("日线", "SH", [], "SH.600001")] * 6
    tracker = DatasetProgress(parts, 3, True, {"日线"})
    for index in range(3):
        tracker.begin(index, {"symbol": "SH.600001", "attempts": [], "error": "no_data" if index == 1 else None})
    tracker.finish()
    restored = DatasetProgress(parts, 3, True, {"日线"})
    restored.restore(tracker.snapshot(None))
    assert restored.carried == {0, 2}
    restored.begin(1, {"symbol": "SH.600001", "attempts": []})
    restored.finish()
    row = restored.snapshot(None)[0]
    assert row["completed_spans"] == [[0, 3]]
    assert row["restored"] == 2 and row["success"] == 1


def test_metric_steps_and_writes():
    """步骤随真实出站与入库切换，结果只统计已结算单元。"""
    tracker = DatasetProgress([("日线", "SH", [], "SH.600519")], 1, False, set())
    item = {"symbol": "SH.600519", "attempts": [], "written": 3}
    tracker.begin(0, item)
    assert tracker.snapshot(None)[0]["step"] == "check"
    item["retries"] = 1
    tracker.next_update = 0
    assert tracker.snapshot("eastmoney")[0]["step"] == "retry"
    item["attempts"].append({"provider": "eastmoney", "error": "no_data"})
    tracker.next_update = 0
    assert tracker.snapshot("tencent")[0]["step"] == "fallback"
    tracker.writing = True
    tracker.next_update = 0
    assert tracker.snapshot("tencent")[0]["step"] == "write"
    tracker.finish()
    row, = tracker.snapshot(None)
    assert row["written"] == 3 and "step" not in row

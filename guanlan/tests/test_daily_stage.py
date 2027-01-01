"""隔离数据库验证日线年度合并和断点恢复。"""

from collections import Counter
from datetime import date, timedelta

import pytest
from guanlan import sync
from guanlan.collection import daily_history, daily_stage, engine, tushare
from guanlan.collection.progress import DatasetProgress
from test_status_files import SYMBOLS, seed

FIRST = date(2025, 12, 31)


@pytest.fixture
def run_history(cfg, monkeypatch):
    with cfg.db() as db:
        seed(db)
        db.execute(
            "UPDATE job SET state='running',generation=1,lease_until=now()+interval '30 seconds'"
        )
    monkeypatch.setattr(daily_history, "MINIMUM", 1)

    def run(needs, n, limit=None, cancel=None, interval=None):
        symbols = list(needs)
        tracker = DatasetProgress([("日线", "SH", [s], s) for s in symbols])
        tracker.begin(0, {"symbol": symbols[0], "attempts": []})
        task = {
            "id": 1,
            "generation": 1,
            "dataset_tracker": tracker,
            "vendor": tushare.PROVIDER,
        }
        calls = []
        changes, received = Counter(), Counter()

        def guard(db, task, progress):
            if cancel and tracker.row.get("batch_done") == cancel:
                raise engine.Stopped
            if not sync.heartbeat(db, task, progress):
                raise engine.Stopped

        def fetch(call, token, ds, day):
            calls.append(day)
            if limit and len(calls) == limit:
                raise tushare.Limited(60)
            if day == FIRST and n > 60:
                assert sum(changes.values()) == 65 * len(symbols)
            return {
                s: {
                    "security_id": s,
                    "trade_date": str(day),
                    "adjust": "none",
                    "open": 10,
                    "low": 9,
                    "high": 12,
                    "close": 11,
                    "volume": 100,
                }
                for s in symbols
            }

        def unavailable(*args):
            raise ValueError("source_rejected")

        monkeypatch.setattr(tushare, "daily_range", interval or unavailable)
        monkeypatch.setattr(tushare, "snapshot", fetch)
        daily_history.collect(
            cfg,
            task,
            10,
            None,
            "fixture",
            needs,
            FIRST,
            FIRST + timedelta(days=n),
            guard,
            engine.normalize,
            engine.store_daily,
            changes,
            received,
        )
        assert changes == received
        return calls, sum(changes.values())

    return run


def rows(cfg):
    with cfg.db() as db:
        return db.facts("daily_bar", "SELECT count(*) n FROM daily_bar").fetchone()["n"]


def test_year_and_direct_day(cfg, run_history, monkeypatch):
    monkeypatch.setattr(daily_stage, "BUFFER_BYTES", 1)
    needs = dict.fromkeys(SYMBOLS, (1 << 66) - 1)
    calls, count = run_history(needs, 65)
    assert len(calls) == 66 and count == rows(cfg) == 128 * 66
    assert len(list(cfg.warehouse_dir.rglob("*.parquet"))) == 256
    assert not any(needs.values())

    def forbidden(**kwargs):
        pytest.fail("单日不应创建暂存文件")

    monkeypatch.setattr(daily_stage, "SpooledTemporaryFile", forbidden)
    needs[SYMBOLS[0]] = 1 << 66
    assert run_history(needs, 66) == ([FIRST + timedelta(days=66)], 1)
    assert run_history(needs, 66) == ([], 0)
    assert rows(cfg) == 128 * 66 + 1


def test_limit_cancel_resume(cfg, run_history, monkeypatch):
    monkeypatch.setattr(daily_stage, "GROUP_SIZE", 1)
    a, b = SYMBOLS[:2]
    needs = {a: 15, b: 15}
    assert run_history(needs, 3, limit=3)[1] == 4
    assert needs == {a: 3, b: 3}
    with pytest.raises(engine.Stopped):
        run_history(needs, 1, cancel=2)
    assert needs == {a: 1, b: 3}
    assert rows(cfg) == 5
    assert run_history(needs, 1)[1] == 3
    assert rows(cfg) == 8


def test_range_resume_after_limit(cfg, run_history, monkeypatch):
    """首组跨年写入，第二组限流。恢复时仅请求未提交的两只股票。"""
    monkeypatch.setattr(cfg, "tushare_daily_batch_size", 2)
    symbols = SYMBOLS[:4]
    needs = dict.fromkeys(symbols, 3)
    calls = []

    def interval(call, token, group, start, end):
        calls.append(group)
        if len(calls) == 2:
            raise tushare.Limited(60)
        return {
            day: {
                s: {
                    "security_id": s,
                    "trade_date": str(day),
                    "adjust": "none",
                    "open": 10,
                    "low": 9,
                    "high": 12,
                    "close": 11,
                    "volume": 100,
                }
                for s in group
            }
            for day in (start, end)
        }

    assert run_history(needs, 1, interval=interval) == ([], 4)
    assert rows(cfg) == 4 and calls == [symbols[:2], symbols[2:]]
    assert run_history(needs, 1, interval=interval) == ([], 4)
    assert rows(cfg) == 8 and calls[2:] == [symbols[2:]]
    assert not any(needs.values())


def test_empty_range_switches_to_snapshots(cfg, run_history, monkeypatch):
    """多股返回成功空表时本组也要重取，不再重复请求后续空组。"""
    monkeypatch.setattr(cfg, "tushare_daily_batch_size", 2)
    groups = []

    def empty(call, token, group, start, end):
        groups.append(group)
        return {}

    needs = dict.fromkeys(SYMBOLS[:6], 3)
    calls, written = run_history(needs, 1, interval=empty)
    assert groups == [SYMBOLS[:2]]
    assert calls == [FIRST + timedelta(days=1), FIRST]
    assert written == rows(cfg) == 12
    assert not any(needs.values())
    assert run_history(needs, 1, interval=empty) == ([], 0)

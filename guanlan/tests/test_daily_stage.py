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

    def run(needs, n, limit=None, cancel=None, interval=None, omit=None):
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
                if (s, day) != omit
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
    monkeypatch.setattr(daily_history, "MINIMUM", 5)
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


def test_dense_days_prefer_snapshots(cfg, run_history, monkeypatch):
    """密集缺口直接走日期截面，无需先探测多代码区间。"""
    monkeypatch.setattr(cfg, "tushare_daily_batch_size", 2)
    groups = []

    def empty(call, token, group, start, end):
        groups.append(group)
        return {}

    needs = dict.fromkeys(SYMBOLS[:6], 3)
    calls, written = run_history(needs, 1, interval=empty)
    assert groups == []
    assert calls == [FIRST + timedelta(days=1), FIRST]
    assert written == rows(cfg) == 12
    assert not any(needs.values())
    assert run_history(needs, 1, interval=empty) == ([], 0)


def test_coverage_reuse_and_invalidation(cfg, run_history, monkeypatch):
    """旧分区按年补建，复查和扩档只读索引，移除与修订后重新暴露缺口。"""
    from guanlan import warehouse
    from test_status_files import put

    symbol = SYMBOLS[0]
    assert run_history({symbol: 5}, 2)[1] == 2
    with cfg.db() as db:
        put(db, [symbol], day=FIRST + timedelta(days=1))
    with cfg.db() as db:
        db.execute("UPDATE parquet_file SET covered_days=NULL")

    def gaps(calendar):
        with cfg.db() as db:
            return daily_history.masks(
                db, [symbol], FIRST, FIRST + timedelta(days=3), {}, {"SH": calendar}
            )[symbol]

    assert gaps(7) == 0
    with monkeypatch.context() as patch:
        patch.setattr(
            warehouse.WarehouseConnection,
            "facts",
            lambda *_a, **_kw: pytest.fail("重复扫描文件"),
        )
        assert gaps(15) == 8
        assert gaps(7) == 0
    with cfg.db() as db:
        put(db, [symbol], suspended=False, day=FIRST + timedelta(days=1))
    assert gaps(7) == 2
    with cfg.db() as db:
        db.remove("daily_bar", symbol)
    assert gaps(7) == 7


def test_coverage_progress_keeps_checkpoint():
    """覆盖预览不推进逐股断点，逐股结算不重复累计已补齐的证券。"""
    a, b, c = SYMBOLS[:3]
    tracker = DatasetProgress([("日线", "SH", [s], s) for s in (a, b, c)])
    tracker.begin(0, {"symbol": a, "attempts": [], "skipped": "covered"})
    tracker.row.update(daily_covered=1, daily_filled=1)
    tracker.daily_pending = {c}
    assert tracker.visible_progress(10) == 66
    assert tracker.checkpoint == 0
    tracker.begin(1, {"symbol": b, "attempts": []})
    tracker.begin(2, {"symbol": c, "attempts": []})
    tracker.finish()
    assert tracker.row["daily_filled"] == 2
    assert tracker.checkpoint == 3


def test_snapshot_completion_per_symbol(cfg, run_history):
    """同批截面中乙补齐，甲缺行。跨年提交及恢复均按各自缺口判断完成。"""
    a, b = SYMBOLS[:2]
    needs = {a: 3, b: 2}
    last = FIRST + timedelta(days=1)
    assert run_history(needs, 1, omit=(a, FIRST)) == ([last, FIRST], 2)
    assert needs == {a: 1, b: 0}
    with cfg.db() as db:
        for symbol, expected in ((a, {"error": "incomplete"}), (b, {})):
            item = {}
            daily_history.verify_fill(
                db, symbol, 3 if symbol == a else 2, FIRST, last, item
            )
            assert item == expected
    assert run_history(needs, 1) == ([FIRST], 1)
    assert not any(needs.values())

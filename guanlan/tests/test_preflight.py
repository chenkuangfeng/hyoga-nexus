"""隔离库覆盖批量预检、日期缺口、状态小事务与派生依赖。"""

from datetime import timedelta
from time import monotonic

import duckdb
from guanlan import jobs, schedules
from guanlan.collection import engine, plans, preflight, status_history
from guanlan.collection.catalog import OWNER, Selection
from guanlan.collection.progress import DatasetProgress
from guanlan.warehouse import WarehouseConnection
from test_closing import DAY, NOW


def test_policies():
    """新增项必须有注册策略。快照、字典、盘中和正式复权因子不能凭通用水位跳过。"""
    from collections import Counter

    counts = Counter(map(preflight.policy, OWNER))
    print(counts)
    assert sum(counts.values()) == len(OWNER)
    assert counts["derived"] == counts["board"] == 2
    for ds in ("行情快照", "证券", "分钟", "复权因子", "交易状态", "指数"):
        assert preflight.policy(ds) == "specialized"


def test_missing_daily(cfg, monkeypatch):
    """按 NAS 的 8394 只规模验证，不允许打开 DuckDB、逐股连接或记录虚假水位。"""

    def forbidden(*args, **kwargs):
        raise AssertionError("无日线不应计算")

    monkeypatch.setattr(WarehouseConnection, "_open", forbidden)
    with cfg.db() as db:
        db.execute("""INSERT INTO job(kind,request_key,payload,state)
            VALUES ('collection','fixture','{}','succeeded')""")
        db.execute(
            """INSERT INTO security_master(market,symbol,business_date,provider,identity_key,job_id,name,list_date)
            SELECT 'SH','SH.'||i,%s,'csv',i::text,1,'样本',%s
            FROM generate_series(600000,608393) i""",
            (DAY, DAY),
        )
        for owner, ds in [("flows", "筹码分布"), ("prices", "技术指标")]:
            schedules.update_task(
                db,
                owner,
                collection=Selection(
                    source="auto",
                    years=3,
                    datasets=[ds],
                    rules={ds: {"scope": "market"}},
                ),
            )
        ids = plans.dispatch(db, "close", "empty", NOW, manual=True)
        assert len(ids) == 2
    count = 0
    original = engine.guard

    def guard(*args, **kwargs):
        nonlocal count
        count += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(engine, "guard", guard)
    start = monotonic()
    assert jobs.run_one(cfg) and jobs.run_one(cfg)
    print("2 x 8394", monotonic() - start, "guards", count)
    assert count < 45
    with cfg.db() as db:
        for row in db.execute(
            "SELECT state,dataset_progress FROM job WHERE id=ANY(%s)", (ids,)
        ):
            assert row["state"] == "succeeded"
            metric = row["dataset_progress"][0]
            assert metric["skip_reasons"] == {"missing_daily": 8394}
            assert metric["written"] == 0
        assert not db.execute("SELECT 1 FROM sync_cursor").fetchone()


def test_cursor_gaps(cfg):
    """首尾相同但内部缺一天必须继续采集。"""
    with cfg.db() as db:
        for day in (DAY - timedelta(days=2), DAY):
            engine._advance_cursors(
                db, "利润表", "SH", ["SH.600001", "SH.600002"], day, day
            )
        middle = DAY - timedelta(days=1)
        engine._advance_cursors(db, "利润表", "SH", ["SH.600001"], middle, middle)
    parts = [("利润表", "SH", [s], s) for s in ("SH.600001", "SH.600002")]
    check = preflight.Preflight(parts, {})
    assert [
        check.check(
            cfg,
            {"window_mode": "history"},
            i,
            DAY - timedelta(days=2),
            DAY,
            "auto",
            lambda *_: None,
            0,
        )
        for i in range(2)
    ] == ["covered", None]


def test_status_chunks(cfg, monkeypatch):
    """模拟合并阶段内存不足。减小批次重试，落盘后的二次预检不能漏掉任何日期。"""
    symbols = [f"SH.{600000 + i}" for i in range(65)]
    parts = [("交易状态", "SH", [s], s) for s in symbols]
    tracker = DatasetProgress(parts)
    tracker.begin(0, {"symbol": symbols[0], "attempts": []})
    tracker.row["days_total"] = 3
    task = {"id": 1, "dataset_tracker": tracker}
    with cfg.db() as db:
        db.execute(
            "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','fixture','{}','succeeded')"
        )
    calls = []

    def fetch(call, ds, market, members, start, end, cache):
        calls.append(start)
        for symbol in symbols:
            yield {"security_id": symbol, "trade_date": str(start), "suspended": True}

    original = engine.store
    writes = []

    def store(db, task, ds, market, source, rows, **kwargs):
        writes.append(len(rows))
        if len(rows) > 48:
            raise duckdb.OutOfMemoryException("test")
        return original(db, task, ds, market, source, rows, **kwargs)

    monkeypatch.setattr(engine, "guard", lambda *_: None)
    monkeypatch.setattr(engine.feeds, "baostock", fetch)
    monkeypatch.setattr(engine, "store", store)
    results = engine._status_history(
        cfg, task, 0, dict.fromkeys(symbols, 7), DAY - timedelta(days=2)
    )
    assert len(calls) == 3 and max(writes) == status_history.MAX_SYMBOLS * 3
    assert all(row["received"] == row["written"] == 3 for row in results.values())
    with cfg.db() as db:
        assert (
            db.execute(
                "select sum(records) n from parquet_file where dataset='security_status'"
            ).fetchone()["n"]
            == 195
        )
        assert (
            db.execute(
                "select count(*) n from sync_cursor where covered_dates @> %s::date",
                (DAY,),
            ).fetchone()["n"]
            == 65
        )


def test_dependencies(cfg):
    """同批日线执行期间，另一个工作进程不能提前开始筹码。"""
    with cfg.db() as db:
        for owner, ds in [("flows", "筹码分布"), ("prices", "日线")]:
            schedules.update_task(
                db,
                owner,
                collection=Selection(
                    source="auto", years=1, datasets=[ds], symbols=["SH.600001"]
                ),
            )
        ids = plans.dispatch(db, "close", "deps", NOW, manual=True)
        assert len(ids) == 2
        assert jobs.claim(db)["schedule_code"] == "prices"
        assert not jobs.claim(db)


def test_board_prefix(cfg):
    """探测过的前段短期复用，仍补中间缺日，扩大范围时重新探测。"""
    ds = "同花顺概念日线"
    start = DAY - timedelta(days=3)
    first = start + timedelta(days=1)
    with cfg.db() as db:
        db.execute(
            "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','fixture','{}','succeeded')"
        )

        def observe(day):
            db.execute(
                """INSERT INTO public_ths_concept_daily
                (market,business_date,provider,identity_key,job_id,subject)
                VALUES ('SH',%s,'ths',%s,1,'样本')""",
                (day, str(day)),
            )

        observe(first)
        observe(DAY)
        preflight.record_prefix(
            db, ds, "SH", "样本", start, [{"d": str(first)}], {DAY.year}
        )
        assert preflight._boards(db, ds, "SH", ["样本"], start, DAY)["样本"] == {
            DAY.year
        }
        observe(DAY - timedelta(days=1))
        assert not preflight._boards(db, ds, "SH", ["样本"], start, DAY)["样本"]
        assert preflight._boards(
            db, ds, "SH", ["样本"], start - timedelta(days=1), DAY
        )["样本"]


def test_closed_index(cfg, monkeypatch):
    """明确休市的尾日不再消耗指数额度。"""
    with cfg.db() as db:
        db.execute(
            "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','fixture','{}','succeeded')"
        )
        db.execute(
            """INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
            VALUES ('SH',%s,%s,'csv','a',1,false)""",
            (DAY, DAY),
        )
    monkeypatch.setattr(engine, "guard", lambda *_: None)
    item = {}
    engine._tushare_indices(
        cfg,
        {"payload": {}, "window_mode": "history"},
        0,
        None,
        "SH",
        DAY,
        DAY,
        item,
        None,
    )
    assert item["skipped"] == "market_closed"


def test_derivative_revisions(cfg):
    """真实计算完成后可直接命中两种预检，历史日线修订使两者失效。"""
    from fact_seed import bars
    from test_incremental_plans import run

    symbol = "SH.600001"
    start = DAY - timedelta(days=69)
    with cfg.db() as db:
        db.execute(
            "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','fixture','{}','succeeded')"
        )
        bars(db, symbol, start, 70, volume=100, turnover=0.1)
        for owner, ds in (("prices", "技术指标"), ("flows", "筹码分布")):
            schedules.update_task(
                db,
                owner,
                collection=Selection(
                    source="auto",
                    years=1,
                    datasets=[ds],
                    rules={ds: {"scope": "market"}},
                ),
            )
        db.execute(
            """INSERT INTO security_master(market,symbol,business_date,provider,identity_key,job_id,name,list_date)
                VALUES ('SH',%s,%s,'csv','s',1,'样本',%s)""",
            (symbol, DAY, start),
        )
    for owner in ("prices", "flows"):
        job = run(cfg, owner, owner, NOW)
        assert job["state"] == "succeeded" and job["result"][0]["written"], job[
            "result"
        ]
    with cfg.db() as db:
        for ds, reason in (("技术指标", "no_new_bars"), ("筹码分布", "covered")):
            assert preflight._derived(db, ds, [symbol], start, DAY) == {symbol: reason}
        bars(db, symbol, DAY - timedelta(days=2), 1, closing=16, turnover=0.2)
    with cfg.db() as db:
        for ds in ("技术指标", "筹码分布"):
            assert not preflight._derived(db, ds, [symbol], start, DAY)


def test_status_single_failure(cfg, monkeypatch):
    """拆到单只仍失败时，之前的成功计数和水位保留。"""
    symbols = ["SH.600001", "SH.600002"]
    tracker = DatasetProgress([("交易状态", "SH", [s], s) for s in symbols])
    tracker.begin(0, {"symbol": symbols[0], "attempts": []})
    tracker.row["days_total"] = 1
    with cfg.db() as db:
        db.execute(
            "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','fixture','{}','succeeded')"
        )

    def fetch(*args):
        for symbol in symbols:
            yield {"security_id": symbol, "trade_date": str(DAY), "suspended": True}

    original = engine.store

    def store(db, task, ds, market, source, rows, **kwargs):
        if any(row["s"] == symbols[1] for row in rows):
            raise duckdb.OutOfMemoryException("test")
        return original(db, task, ds, market, source, rows, **kwargs)

    monkeypatch.setattr(engine, "guard", lambda *_: None)
    monkeypatch.setattr(engine.feeds, "baostock", fetch)
    monkeypatch.setattr(engine, "store", store)
    outcomes = engine._status_history(
        cfg, {"id": 1, "dataset_tracker": tracker}, 0, dict.fromkeys(symbols, 1), DAY
    )
    assert outcomes[symbols[0]]["written"] == 1
    assert outcomes[symbols[1]]["error"] == "status_memory_limit"
    with cfg.db() as db:
        assert [
            r["symbol"] for r in db.execute("SELECT symbol FROM sync_cursor")
        ] == symbols[:1]

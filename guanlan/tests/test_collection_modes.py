"""统一计划操作。全部使用隔离库和模拟来源。"""

from datetime import timedelta

import httpx
import pytest
from fastapi import HTTPException
from guanlan import jobs, schedules
from guanlan.collection import engine, modes, plans
from guanlan.collection.catalog import OWNER, Selection
from guanlan.collection.tet import Fetcher
from test_closing import CODES, DAY, NOW, prepare
from test_tushare import configure


def submit(db, key, mode, datasets=None, now=NOW):
    """模拟计划接口已持有计划锁的派发。"""
    return plans.dispatch(
        db,
        "close",
        key,
        now,
        manual=True,
        operation=modes.Operation(mode=mode, datasets=datasets or []),
    )


def test_all_modes():
    assert all(isinstance(modes.replayable(ds), bool) for ds in OWNER)
    assert not modes.replayable("行情快照")
    start, first = DAY - timedelta(days=30), DAY - timedelta(days=10)
    assert modes.windows("incremental", start, DAY, first, DAY) == []
    assert modes.windows("incremental", start, DAY, first, DAY, 2) == [
        (DAY - timedelta(days=1), DAY)
    ]
    assert modes.windows("history", start, DAY, first, DAY) == [
        (start, first - timedelta(days=1))
    ]


def test_snapshot_once(cfg, monkeypatch):
    calls = []

    def request(self, method, url, **kwargs):
        body = kwargs["json"]
        calls.append(body["params"])
        return httpx.Response(
            200,
            request=httpx.Request(method, url),
            json={
                "code": 0,
                "data": {
                    "fields": body["fields"].split(","),
                    "items": [
                        [code + ".SH", "20260108", 10, 12, 8, 11, 10, 20, 10, 10]
                        for code in CODES
                    ],
                },
            },
        )

    configure(cfg)
    monkeypatch.setattr(engine.CollectionClient, "request", request)
    with cfg.db() as db:
        prepare(db, "auto", ["日线"])
        with pytest.raises(HTTPException):
            submit(db, "bad", "force")
    for i, mode in enumerate(["incremental", "incremental", "history"]):
        with cfg.db() as db:
            ids = submit(db, str(i), mode)
            assert ids and ids == submit(db, str(i), mode)
            assert not submit(db, "busy", "incremental")
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            job = db.execute("select * from job where id=%s", (ids[0],)).fetchone()
            assert job["state"] == "succeeded", job["result"]
    assert calls == [{"trade_date": "20260108"}]


def test_force_resume(cfg, monkeypatch):
    calls = []

    def fetch(q, *args):
        (symbol,) = q.symbols
        calls.append(symbol)
        if len(calls) == 2:
            with cfg.db() as db:
                assert schedules.stop_active(db, "reports")
        yield {
            "security_id": symbol,
            "trade_date": str(q.end),
            "basis": "TTM/MRQ",
            "pe": 10,
        }

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    a, b = "SH.600001", "SH.600002"
    with cfg.db() as db:
        schedules.update_task(
            db,
            "reports",
            collection=Selection(
                source="eastmoney", datasets=["估值"], symbols=[a, b], years=1
            ),
        )
        assert submit(db, "force", "force", ["估值"])
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        ids = submit(db, "continue", "resume", now=NOW + timedelta(days=1))
        payload = db.execute(
            "select payload from job where id=%s", (ids[0],)
        ).fetchone()["payload"]
        assert payload["checkpoint"] == 1 and payload["end"] == str(DAY)
    assert jobs.run_one(cfg)
    assert calls == [a, b, b]
    with cfg.db() as db, pytest.raises(HTTPException, match="no_checkpoint"):
        submit(db, "again", "resume")


def test_disjoint_intervals(cfg):
    """首尾之间的空洞不触发普通采集。"""
    day = timedelta(days=1)
    with cfg.db() as db:
        for current in (DAY - 2 * day, DAY, DAY):
            engine._advance_cursors(db, "席位", "SH", [], current, current)
        assert modes.missing(db, "席位", "SH", [], DAY - 2 * day, DAY) == {
            "": []
        }
        engine._advance_cursors(db, "席位", "SH", [], DAY - day, DAY - day)
        assert modes.missing(db, "席位", "SH", [], DAY - 2 * day, DAY) == {"": []}


def test_history_only_interior_gap(cfg):
    """普通计划跳过中间缺口，独立事实核验仍能定位缺失交易日。"""
    from fact_seed import bars
    from guanlan.collection import closing, universe

    symbol = "SH.600001"
    first = DAY - timedelta(days=2)
    middle = DAY - timedelta(days=1)
    with cfg.db() as db:
        prepare(db, "auto", ["日线"])
        db.execute(
            """INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
            SELECT 'SH',d,d,'csv',d::text,1,true FROM unnest(%s::date[]) d""",
            ([first, middle],),
        )
        bars(db, symbol, first, 1)
        bars(db, symbol, DAY, 1)
    with cfg.db() as db:
        assert closing.covered_history(
            db, "日线", [symbol], first, DAY, incremental=True
        ) == {symbol}
        assert closing.covered_history(db, "日线", [symbol], first, DAY) == {symbol}
        assert not universe.scheduled_gaps(db, "日线", symbol, first, DAY, tracked=True)
        assert universe.scheduled_gaps(db, "日线", symbol, first, DAY) == [
            (middle, middle)
        ]
        assert not universe.scheduled_gaps(
            db, "日线", symbol, first, DAY, incremental=True
        )
        assert universe.scheduled_gaps(
            db, "日线", symbol, first, DAY, incremental=True, revision=1
        ) == [(DAY, DAY)]
        assert universe.scheduled_gaps(db, "日线", symbol, first, DAY, force=True) == [
            (first, DAY)
        ]


def test_resume_scope_changed(cfg):
    """修改年限或成员范围后禁止跨授权恢复。"""
    with cfg.db() as db:
        prepare(db, "auto", ["日线"])
        assert submit(db, "prior", "history")
        assert schedules.stop_active(db, "universe")
        schedules.update_task(
            db,
            "universe",
            collection=Selection(
                source="auto", exchanges=["SH"], datasets=["日线"], years=2
            ),
        )
    with cfg.db() as db, pytest.raises(HTTPException, match="scope_changed"):
        submit(db, "stale", "resume")


def test_public_intervals():
    from guanlan.collection.public import requests_for
    from guanlan.collection.public_catalog import DATASETS

    target = {DATASETS["同花顺行业日线"].scope: ["行业A"]}
    args = ("同花顺行业日线", [], DAY - timedelta(days=30), DAY, target, {"行业A": {DAY}})
    assert not list(requests_for(*args, mode="incremental"))
    assert (
        next(requests_for(*args, mode="incremental", revision=1))[2]["start_date"]
        == "20260108"
    )
    assert next(requests_for(*args, mode="history"))[2]["end_date"] == "20260107"


def test_plan_window(cfg):
    """计划回看配置传递到按首尾扩展的历史任务。"""
    from fastapi.testclient import TestClient
    from guanlan.api import create_app

    with cfg.db() as db:
        prepare(db, "auto", ["日线"])
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        clock = next(row for row in c.get("plans").json() if row["code"] == "close")
        change = {
            k: clock[k] for k in ("revision", "enabled", "config", "schedule_type")
        }
        assert (
            c.put(
                "plans/close", json={**change, "revisions": {"日线": 367}}
            ).status_code
            == 422
        )
        assert c.put(
            "plans/close", json={**change, "revisions": {"日线": 2}}
        ).is_success
    with cfg.db() as db:
        ids = plans.dispatch(db, "close", "schedule", NOW)
        payload = db.execute("SELECT payload FROM job WHERE id=%s", (ids[0],)).fetchone()["payload"]
        assert payload["operation"] == "history" and payload["revisions"] == {"日线": 2}


def test_status_by_day(cfg, monkeypatch):
    """统一查缺，三只股票的同日状态只请求一次，重复补齐不再调用行情接口。"""
    calls = []
    prior = DAY - timedelta(days=1)

    def fetch(call, ds, market, symbols, start, end, cache):
        call(None)
        if ds == "日历":
            for i in range((end - start).days + 1):
                day = start + timedelta(days=i)
                yield {"calendar_date": str(day), "is_open": day in (prior, DAY)}
            return
        assert ds == "全市场交易状态"
        calls.append(start)
        for code in CODES:
            yield {
                "security_id": "SH." + code,
                "trade_date": str(start),
                "suspended": True,
            }

    monkeypatch.setattr(
        Fetcher,
        "extract_data",
        staticmethod(lambda *_: pytest.fail("停牌股不应请求日线")),
    )
    monkeypatch.setattr(engine.feeds, "baostock", fetch)
    monkeypatch.setattr(engine, "reserve", lambda *_: True)
    with cfg.db() as db:
        prepare(db, "baostock", ["交易状态", "日线"])
    for key in ("first", "repeat"):
        with cfg.db() as db:
            ids = plans.dispatch(db, "close", key, NOW, manual=key == "first")
        assert len(ids) == 2
        for jid, ds in zip(ids, ("交易状态", "日线"), strict=True):
            assert jobs.run_one(cfg)
            with cfg.db() as db:
                job = db.execute("select * from job where id=%s", (jid,)).fetchone()
                assert job["state"] == "succeeded", job["result"]
                assert [(r["dataset"], r["total"]) for r in job["dataset_progress"]] == [(ds, 3)]
                assert len(job["result"]) == 3
    assert calls == [prior, DAY]


def test_every_plan_default_scope(cfg):
    """六个计划的普通请求都自动查缺，保留同批的快照、名录和实时项目。"""
    examples = {
        "base": ("reference", ["证券", "日历"]),
        "live": ("realtime", ["热榜"]),
        "close": ("prices", ["指数"]),
        "capital": ("flows", ["龙虎榜", "席位"]),
        "finance": ("events", ["IPO审核进度"]),
        "other": ("macro", ["汇率"]),
    }
    assert examples.keys() == plans.NAMES.keys()
    with cfg.db() as db:
        for code, (owner, datasets) in examples.items():
            schedules.update_task(
                db, owner, collection=Selection(source="auto", datasets=datasets, years=2)
            )
            for manual in (True, False):
                ids = plans.dispatch(db, code, str(manual), NOW, manual=manual)
                assert ids, code
                payloads = [r["payload"] for r in db.execute(
                    "SELECT payload FROM job WHERE id=ANY(%s) AND schedule_code=%s ORDER BY id",
                    (ids, owner),
                )]
                assert [p["unit_dataset"] for p in payloads] == datasets
                for payload in payloads:
                    assert payload["operation"] == "history"
                    assert payload["selection"]["datasets"] == [payload["unit_dataset"]]
                    assert payload["selection"]["years"] == 2
                db.execute("UPDATE job SET state='cancelled',finished_at=now() WHERE id=ANY(%s)", (ids,))


def test_default_resume(cfg, monkeypatch):
    """同日停止后恢复未完成估值，下一次正常任务和配置变化均重新核对。"""
    a, b = "SH.600001", "SH.600002"
    calls = []

    def fetch(q, *args):
        symbol, = q.symbols
        calls.append(symbol)
        if len(calls) == 2:
            with cfg.db() as db:
                assert schedules.stop_active(db, "reports")
        yield {"security_id": symbol, "trade_date": str(q.end), "basis": "TTM/MRQ", "pe": 10}

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    with cfg.db() as db:
        schedules.update_task(db, "reports", collection=Selection(
            source="eastmoney", datasets=["估值"], symbols=[a, b], years=1
        ))
        assert plans.dispatch(db, "close", "first", NOW, manual=True)
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        job, = plans.dispatch(db, "close", "second", NOW)
        queued = db.execute("SELECT * FROM job WHERE id=%s", (job,)).fetchone()
        assert queued["progress"] > 0 and queued["dataset_progress"][0]["restored"] == 1
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        row = db.execute("SELECT * FROM job WHERE id=%s", (job,)).fetchone()
        assert row["state"] == "succeeded" and row["result"][0]["skipped"] == "resumed"
        assert row["dataset_progress"][0]["success"] == 1
        assert row["dataset_progress"][0]["skipped"] == 1
        assert calls == [a, b, b]
        db.execute("UPDATE job SET state='cancelled' WHERE id=%s", (job,))
        later, = plans.dispatch(db, "close", "later", NOW + timedelta(days=1), manual=True)
        assert not db.execute("SELECT payload FROM job WHERE id=%s", (later,)).fetchone()["payload"].get("auto_resume")


def test_daily_resume_frozen_priority(cfg):
    """兼容旧日线前缀，已落盘股票会改变新名单优先级，续跑必须保留旧顺序。"""
    from psycopg.types.json import Jsonb

    with cfg.db() as db:
        prepare(db, "auto", ["日线"])
        job, = plans.dispatch(db, "close", "initial", NOW, manual=True)
        rows = [{"dataset": "日线", "phase": None, "unit": "只", "total": 3}]
        db.execute("""UPDATE job SET state='cancelled',finished_at=now(),completed_units=2,
                   dataset_progress=%s, payload=payload||'{"daily_first":["SH.600003","SH.600002"]}'
                   WHERE id=%s""", (Jsonb(rows), job))
        next_job, = plans.dispatch(db, "close", "resume", NOW, manual=True)
        task = jobs.claim(db)
        assert task["id"] == next_job
        assert task["payload"]["daily_first"] == ["SH.600003", "SH.600002"]
        assert [row["restored"] for row in task["resume_progress"]] == [2]


def test_resume_catalog(cfg):
    """遍历全目录，历史指标保留成功区间，实时及派生指标重新检查。"""
    from psycopg.types.json import Jsonb

    payload = {"operation": "history", "plan_code": "close", "resolved": ["SH.600001"]}
    rows = [{"dataset": ds, "total": 3, "unit": "只", "completed_spans": [[0, 1], [2, 3]]}
            for ds in OWNER]
    with cfg.db() as db:
        db.execute("""INSERT INTO job(kind,schedule_code,request_key,payload,state,dataset_progress)
                      VALUES('collection','universe','catalog',%s,'cancelled',%s)""",
                   (Jsonb(payload), Jsonb(rows)))
        seeds, _ = modes.interrupted(db, "universe", payload.copy())
        assert len(seeds) == len(OWNER)
        for row in seeds:
            ds = row["dataset"]
            retain = modes.replayable(ds) and ds not in {"分钟", "港股分钟", "逐笔成交", "技术指标", "筹码分布"}
            assert row["completed_spans"] == ([[0, 1], [2, 3]] if retain else []), ds
        assert modes.interrupted(db, "universe", dict(payload, resolved=["SH.600002"])) == (None, 0)


@pytest.mark.parametrize("source", ["auto", "eastmoney"])
def test_unified_mixed_daily_windows(cfg, monkeypatch, source):
    """同批有连续缺口的股票只取一次区间，其余仅缺当天的仍共用批量请求。"""
    intervals, batches = [], []
    monkeypatch.setattr(engine.daily_history, "MINIMUM", 2)

    def request(self, method, url, **kwargs):
        params = kwargs["params"]
        intervals.append((params["secid"], params["beg"], params["end"]))
        data = {"code": "600002", "market": 1, "klines": [
            f"2026-01-{day},10,11,12,10,80,85000,20,10,1,1" for day in ("07", "08")
        ]}
        return httpx.Response(200, request=httpx.Request(method, url), json={"data": data})

    def batch(cfg, task, progress, fetcher, call, members, end, recurring):
        batches.append((members, end))
        return {s: {"received": 1} for s in members}

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    monkeypatch.setattr(engine, "_closing_batch", batch)
    with cfg.db() as db:
        prepare(db, source, ["日线"])
        db.execute("""INSERT INTO trade_calendar
            (market,business_date,calendar_date,provider,identity_key,job_id,is_open)
            VALUES ('SH','2026-01-07','2026-01-07','csv','prior',1,true)""")
        db.execute("UPDATE security_master SET list_date='2026-01-08' WHERE symbol!='SH.600002'")
        job, = plans.dispatch(db, "close", "mixed", NOW, manual=True)
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        result = db.execute("SELECT * FROM job WHERE id=%s", (job,)).fetchone()
        assert len(result["result"]) == 3, result["result"]
        assert result["dataset_progress"][0]["total"] == 3
    assert result["state"] == "succeeded", result["result"]
    assert intervals == [("1.600002", "20260107", "20260108")]
    assert batches == [(["SH.600001", "SH.600003"], DAY)]


def test_legacy_daily_progress_is_rechecked(cfg):
    """旧任务完成当日轮不代表已覆盖历史，不继承旧序号。"""
    with cfg.db() as db:
        prepare(db, "auto", ["日线"])
        job, = plans.dispatch(db, "close", "old", NOW, manual=True)
        db.execute("""UPDATE job SET state='cancelled',finished_at=now(),completed_units=3,
                   dataset_progress='[{"dataset":"日线","phase":"current","unit":"只","total":3}]',
                   payload=payload-'unified_window' WHERE id=%s""", (job,))
        next_job, = plans.dispatch(db, "close", "new", NOW, manual=True)
        task = jobs.claim(db)
        assert task["id"] == next_job
        assert not task.get("resume_progress")

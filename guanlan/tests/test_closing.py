"""批量截止日样本，不向真实来源发起请求。"""

from datetime import datetime
from decimal import Decimal
from threading import Barrier

import httpx
import pytest
from guanlan import jobs, schedules
from guanlan.collection import closing, engine
from guanlan.collection.catalog import Selection
from guanlan.collection.tet import Fetcher
from guanlan.market.windows import ZONE

NOW = datetime(2026, 1, 8, 19, tzinfo=ZONE)
DAY = NOW.date()
CODES = ["600001", "600002", "600003"]


def quote(code):
    return {
        "f12": code,
        "f13": 1,
        "f124": int(NOW.replace(hour=15).timestamp()),
        "f2": 11,
        "f3": 10,
        "f4": 1,
        "f5": 80,
        "f6": 85000,
        "f7": 20,
        "f8": 1,
        "f15": 12,
        "f16": 10,
        "f17": 10,
        "f62": 11,
        "f184": 5,
        "f66": 1,
        "f69": 1,
        "f72": 10,
        "f75": 4,
        "f78": -10,
        "f81": -4,
        "f84": -1,
        "f87": -1,
    }


def prepare(db, source, datasets):
    db.execute("""INSERT INTO job(kind,request_key,payload,state)
        VALUES ('collection','fixture','{}','succeeded');
        INSERT INTO security_master(market,symbol,business_date,provider,identity_key,job_id,name,list_date)
        SELECT 'SH','SH.'||i,'2026-01-05','csv',i::text,1,'样本','2026-01-02'
        FROM generate_series(600001,600003) i;
        INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
        VALUES ('SH','2026-01-08','2026-01-08','csv','a',1,true)""")
    schedules.update_task(
        db,
        "universe",
        collection=Selection(
            source=source, exchanges=["SH"], years=1, datasets=datasets
        ),
    )


def execute(cfg, key, trigger="manual"):
    with cfg.db() as db:
        assert engine.enqueue(db, "universe", key, trigger, now=NOW)
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        job = db.execute("SELECT * FROM job WHERE request_key=%s", (key,)).fetchone()
        assert job["state"] == "succeeded", job["result"]
        return job


def test_batch_end_to_end(cfg, monkeypatch):
    calls = []

    def request(self, method, url, **kwargs):
        params = kwargs["params"]
        calls.append(url)
        assert all(code in str(params) for code in CODES)
        if "ulist.np" in url:
            payload = {"data": {"diff": [quote(code) for code in reversed(CODES)]}}
        else:
            payload = {
                "result": {
                    "data": [
                        {
                            "SECURITY_CODE": code,
                            "TOTAL_MARKET_CAP": 1200,
                            "TRADE_DATE": str(DAY),
                            "PE_TTM": 10,
                        }
                        for code in CODES
                    ]
                }
            }
        return httpx.Response(200, json=payload, request=httpx.Request(method, url))

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    with cfg.db() as db:
        prepare(db, "eastmoney", ["日线", "估值", "资金分档"])
    first = execute(cfg, "first", "scheduled")
    assert len(calls) == 3
    assert sum(r["written"] for r in first["result"]) == 21
    with cfg.db() as db:
        bars = db.facts("daily_bar", "SELECT volume,closing,turnover FROM daily_bar")
        assert len(bars) == 3 and bars[0]["volume"] == 8000
        assert bars[0]["closing"] == 11 and bars[0]["turnover"] == Decimal("0.01")
        assert db.execute("SELECT count(*) n FROM capital_flow").fetchone()["n"] == 15
        assert db.execute("SELECT count(*) n FROM sync_cursor").fetchone()["n"] == 9
    second = execute(cfg, "repeat", "scheduled")
    assert len(calls) == 3 and all(r["skipped"] for r in second["result"])


def test_daily_partial(cfg, monkeypatch):
    calls = []

    def request(self, method, url, **kwargs):
        calls.append(url)
        if "ulist.np" in url:
            stale = {**quote(CODES[1]), "f124": int(NOW.replace(hour=14).timestamp())}
            payload = {"data": {"diff": [quote(CODES[0]), stale]}}
        else:
            code = kwargs["params"]["secid"].split(".")[1]
            assert code != CODES[0]
            payload = {
                "data": {
                    "code": code,
                    "market": 1,
                    "klines": ["2026-01-08,10,11,12,10,80,85000,20,10,1,1"],
                }
            }
        return httpx.Response(200, json=payload, request=httpx.Request(method, url))

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    with cfg.db() as db:
        prepare(db, "eastmoney", ["日线"])
    job = execute(cfg, "partial")
    assert len(calls) == 3
    assert [len(r["attempts"]) for r in job["result"]] == [1, 2, 2]
    assert job["dataset_progress"][0]["success"] == 3


def test_status_and_identity(cfg, monkeypatch):
    calls = []

    def request(self, method, url, **kwargs):
        calls.append(url)
        lines = []
        for code in CODES:
            if code not in url:
                continue
            fields = [""] * 50
            fields[1], fields[2], fields[30], fields[40] = (
                "样本",
                code,
                "20260108150000",
                "S",
            )
            fields[47], fields[48] = "11", "9"
            lines.append(f'v_sh{code}="{"~".join(fields)}";')
        return httpx.Response(
            200,
            content="\n".join(lines).encode("gb18030"),
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    with cfg.db() as db:
        prepare(db, "tencent", ["交易状态", "日线"])
    job = execute(cfg, "status")
    assert len(calls) == 1 and job["dataset_progress"][0]["success"] == 3
    with cfg.db() as db:
        # 模拟后两只尚未落盘，上一条作业已经暂停。
        db.remove("security_status", "SH.600002")
        db.remove("security_status", "SH.600003")
        assert engine.enqueue(db, "universe", "stopped", "manual", now=NOW)
        assert schedules.stop_active(db, "universe")
    resumed = execute(cfg, "resumed")
    assert resumed["dataset_progress"][0]["skipped"] == 1
    assert len(calls) == 2 and calls[-1].endswith("sh600002,sh600003")
    q = Fetcher.transform_query("eastmoney", "日线", "SH", ["SH.600001"], DAY, DAY)
    with pytest.raises(ValueError, match="identity"):
        list(
            closing.extract(
                q,
                lambda *a, **kw: httpx.Response(
                    200, json={"data": {"diff": [quote("600002")]}}
                ),
            )
        )


def test_paused_initialization_keeps_status(cfg, monkeypatch):
    """首股提交后取消在途批次，续采先发布覆盖基数，再并发取未落盘两股。"""
    phase = "pause"
    overlap = Barrier(2, timeout=10)
    snapshots = []
    commits = []
    store = engine.store

    def record(db, task, ds, market, source, rows, **kwargs):
        if ds == "交易状态":
            commits.append({row["s"] for row in rows})
        return store(db, task, ds, market, source, rows, **kwargs)

    monkeypatch.setattr(engine, "store", record)
    calls = []

    def fetch(q, *args):
        assert q.dataset == "交易状态"
        symbol = q.symbols[0]
        calls.append(symbol)
        if phase == "pause" and symbol == "SH.600002":
            with cfg.db() as db:
                assert schedules.stop_active(db, "universe")
        if phase == "resume":
            overlap.wait()
            with cfg.db() as db:
                snapshots.append(db.execute(
                    "SELECT progress,dataset_progress FROM job WHERE request_key='resume'"
                ).fetchone())
        if phase == "holes":
            assert q.start == q.end == DAY.replace(day=7)
        yield {
            "security_id": symbol,
            "trade_date": str(q.end),
            "suspended": True,
            "risk_tag": "0",
        }

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    with cfg.db() as db:
        prepare(db, "baostock", ["交易状态", "日线"])
        # 补齐样本中的休市日，避免日线初始化对未知日历另行请求。
        db.execute("""INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
            SELECT 'SH',d,d,'csv',d::text,1,false FROM generate_series(
                '2026-01-02'::date,'2026-01-07'::date,'1 day'::interval) d""")
        assert engine.enqueue(
            db, "universe", "pause", "manual", initialize=True, now=NOW
        )
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        assert (
            db.execute("SELECT state FROM job WHERE request_key='pause'").fetchone()[
                "state"
            ]
            == "cancelled"
        )
        assert list(
            db.facts("security_status", "SELECT symbol FROM security_status")
        ) == [{"symbol": "SH.600001"}]
        assert engine.enqueue(
            db, "universe", "resume", "manual", initialize=True, now=NOW
        )
    phase = "resume"
    calls.clear()
    assert jobs.run_one(cfg)
    assert len(snapshots) == 2
    for snapshot in snapshots:
        assert snapshot["progress"] == 16
        row = snapshot["dataset_progress"][0]
        assert row["restored"] == row["skipped"] == 1
        assert row["success"] == 0 and row["batch_size"] == 2
    assert commits == [{"SH.600001"}, {"SH.600002", "SH.600003"}]
    with cfg.db() as db:
        summary = db.execute(
            "SELECT dataset_progress FROM job WHERE request_key='resume'"
        ).fetchone()["dataset_progress"][0]
        assert summary["skipped"] == 1 and summary["success"] == 2
        assert sorted(calls) == ["SH.600002", "SH.600003"]
        assert (
            closing.covered_status(db, ["SH.600001"], "tencent", DAY, DAY, False)
            == set()
        )
        assert closing.covered_status(
            db, ["SH.600001"], "baostock", DAY, DAY, False
        ) == {"SH.600001"}
        db.execute("UPDATE trade_calendar SET is_open=true WHERE business_date='2026-01-07'")
        assert not closing.covered_status(
            db, ["SH.600001"], "baostock", DAY.replace(day=2), DAY, True
        )
        assert engine.enqueue(
            db, "universe", "holes", "manual", initialize=True, now=NOW
        )
    phase = "holes"
    calls.clear()
    assert jobs.run_one(cfg)
    assert sorted(calls) == ["SH.600001", "SH.600002", "SH.600003"]
    with cfg.db() as db:
        assert (
            db.execute("SELECT state FROM job WHERE request_key='holes'").fetchone()[
                "state"
            ]
            == "succeeded"
        )
        assert closing.covered_status(
            db, ["SH.600001"], "baostock", DAY.replace(day=2), DAY, True
        ) == {"SH.600001"}


@pytest.mark.parametrize("failure", ["identity", "network_error"])
def test_initial_status_isolates_failure(cfg, monkeypatch, failure):
    """批内错股和拒绝访问不切换来源，不给失败证券写水位，成功同伴仍可提交。"""
    monkeypatch.setattr(engine.universe, "missing", lambda *_: [])
    authorized = []

    def fetch(q, call, *args):
        call(None)
        symbol = q.symbols[0]
        authorized.append(symbol)
        if symbol == "SH.600002" and failure == "network_error":
            httpx.Response(403, request=httpx.Request("GET", "https://example.invalid")).raise_for_status()
        yield {
            "security_id": "SH.600001" if symbol == "SH.600002" else symbol,
            "trade_date": str(q.end),
            "suspended": False,
            "risk_tag": "0",
        }

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    with cfg.db() as db:
        prepare(db, "auto", ["交易状态", "日线"])
        assert engine.enqueue(db, "universe", "identity", "manual", initialize=True, now=NOW)
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        job = db.execute("SELECT * FROM job WHERE request_key='identity'").fetchone()
        assert sorted(authorized) == ["SH.600001", "SH.600002", "SH.600003"]
        assert job["state"] == "partial"
        assert job["result"][1]["error"] == failure
        assert len(job["result"][1]["attempts"]) == 1
        assert {r["symbol"] for r in db.execute(
            "SELECT symbol FROM sync_cursor WHERE dataset='交易状态:baostock'"
        )} == {"SH.600001", "SH.600003"}

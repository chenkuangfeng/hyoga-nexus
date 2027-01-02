"""批量截止日样本，不向真实来源发起请求。"""

from plan_data import configure, stop_plan
from datetime import datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from guanlan import jobs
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
    configure(db, collection=Selection(
            source=source, exchanges=["SH"], years=1, datasets=datasets
        ),
    )


def execute(cfg, key, trigger="manual"):
    """按前置依赖顺序运行各数据集，汇总本批断言所需的结果。"""
    from guanlan.collection.plans import selected

    with cfg.db() as db:
        keys = sorted(selected(db,"close"),key=lambda k: {"close/交易状态":0,"close/日线":1}.get(k,2))
        ids = [engine.enqueue(db, dataset, f"{key}:{dataset}", trigger, now=NOW) for dataset in keys]
        assert ids and all(ids)
    for _ in ids:
        assert jobs.run_one(cfg)
    with cfg.db() as db:
        rows = db.execute("SELECT * FROM job WHERE id=ANY(%s) ORDER BY id",(ids,)).fetchall()
        assert all(row["state"]=="succeeded" for row in rows), rows
        return {field:[part for row in rows for part in row[field]] for field in ("result","dataset_progress")}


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
    assert len(first["result"]) == 9
    assert [row["total"] for row in first["dataset_progress"]] == [3, 3, 3]
    assert len(calls) == 3
    assert sum(r["written"] for r in first["result"]) == 21
    with cfg.db() as db:
        bars = db.facts("daily_bar", "SELECT volume,closing,turnover FROM daily_bar")
        assert len(bars) == 3 and bars[0]["volume"] == 8000
        assert bars[0]["closing"] == 11 and bars[0]["turnover"] == Decimal("0.01")
        assert db.execute("SELECT count(*) n FROM capital_flow").fetchone()["n"] == 15
        assert db.execute("SELECT count(*) n FROM collection_cursor").fetchone()["n"] == 9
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
        assert engine.enqueue(db, "close/交易状态", "stopped", "manual", now=NOW)
        assert stop_plan(db, "close")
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
    """同一开市日只出站一次，第二日取消后重跑只请求该日。"""
    calls = []
    first = DAY.replace(day=7)

    def fetch(call, ds, market, symbols, start, end, cache):
        assert ds == "全市场交易状态" and not symbols and start == end
        call(None)
        calls.append(start)
        if len(calls) == 2:
            with cfg.db() as db:
                assert stop_plan(db, "close")
        for code in [*CODES, "600099"]:
            yield {"security_id": "SH." + code, "trade_date": str(start), "suspended": True}

    monkeypatch.setattr(engine.feeds, "baostock", fetch)
    monkeypatch.setattr(engine.universe, "missing", lambda *_: [])
    with cfg.db() as db:
        prepare(db, "baostock", ["交易状态", "日线"])
        db.execute("""INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
            SELECT 'SH',d,d,'csv',d::text,1,d='2026-01-07' FROM generate_series(
                '2026-01-02'::date,'2026-01-07'::date,'1 day'::interval) d""")
        assert engine.enqueue(db, "close/交易状态", "pause", "manual", initialize=True, now=NOW)
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        assert db.execute("SELECT state FROM job WHERE request_key='pause'").fetchone()["state"] == "cancelled"
        assert {(r["symbol"], r["business_date"]) for r in db.facts(
            "security_status", "SELECT symbol,business_date FROM security_status"
        )} == {("SH." + code, first) for code in CODES}
        assert engine.enqueue(db, "close/交易状态", "resume", "manual", initialize=True, now=NOW)
    assert jobs.run_one(cfg)
    assert calls == [first, DAY, DAY]
    with cfg.db() as db:
        job = db.execute("SELECT * FROM job WHERE request_key='resume'").fetchone()
        assert job["state"] == "succeeded"
        assert job["dataset_progress"][0]["success"] == 3
        assert engine.enqueue(db, "close/交易状态", "covered", "manual", initialize=True, now=NOW)
    assert jobs.run_one(cfg)
    assert calls == [first, DAY, DAY]
    with cfg.db() as db:
        job = db.execute("SELECT * FROM job WHERE request_key='covered'").fetchone()
        assert job["dataset_progress"][0]["restored"] == 3
        db.execute("UPDATE trade_calendar SET is_open=true WHERE business_date='2026-01-06'")
        assert engine.enqueue(db, "close/交易状态", "holes", "manual", initialize=True, now=NOW)
    assert jobs.run_one(cfg)
    assert calls == [first, DAY, DAY, DAY.replace(day=6)]


def test_initial_tencent_batch(cfg, monkeypatch):
    """初始化固定腾讯也合并代码，缺项不再展开逐只重试。"""
    calls = []

    def request(self, method, url, **kwargs):
        calls.append(url)
        fields = [""] * 50
        fields[1], fields[2], fields[30], fields[40] = "样本", "600001", "20260108150000", "S"
        fields[47], fields[48] = "11", "9"
        return httpx.Response(200, content=f'v_sh600001="{"~".join(fields)}";'.encode("gb18030"),
                              request=httpx.Request(method, url))

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    monkeypatch.setattr(engine.universe, "missing", lambda *_: [])
    with cfg.db() as db:
        prepare(db, "tencent", ["交易状态", "日线"])
        assert engine.enqueue(db, "close/交易状态", "init", "manual", initialize=True, now=NOW)
    assert jobs.run_one(cfg)
    assert calls == ["https://qt.gtimg.cn/q=sh600001,sh600002,sh600003"]
    with cfg.db() as db:
        row = db.execute("SELECT dataset_progress FROM job WHERE request_key='init'").fetchone()
        assert row["dataset_progress"][0]["success"] == 1
        assert row["dataset_progress"][0]["failed"] == 2


def test_tencent_empty_window_keeps_later_bars(cfg, monkeypatch):
    """早期空页不能挡住后续日线，运行摘要可定位双入口失败和备用恢复。"""
    from guanlan.market import routing
    from guanlan.market.contracts import RawDaily
    from guanlan.market.providers import tencent

    first = DAY.replace(day=6)

    def fetch(client, symbol, start, end):
        rows = [] if start == first else [[str(end), "1", "1", "1", "1"]]
        return RawDaily(symbol, "样本", "CNY", rows)

    def alternate(client, symbol, start, end):
        return fetch(client, symbol, end if symbol.endswith("1") else DAY, end)

    monkeypatch.setattr(tencent, "primary", fetch)
    monkeypatch.setattr(tencent, "secondary", alternate)
    monkeypatch.setattr(routing, "sleep", lambda _: None)
    monkeypatch.setattr(engine, "reserve", lambda *_: True)
    monkeypatch.setattr(engine.universe, "missing", lambda *_: [(first, first), (DAY, DAY)])
    with cfg.db() as db:
        prepare(db, "tencent", ["日线"])
        assert engine.enqueue(db, "close/日线", "daily", "manual", initialize=True, now=NOW)
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        job = db.execute("SELECT * FROM job WHERE request_key='daily'").fetchone()
        assert job["state"] == "partial"
        row = job["dataset_progress"][0]
        assert row["failed"] == 1 and row["success"] == 2
        issue = next(i for i in row["issues"] if i["provider"] == "tencent")
        assert issue["count"] == 3 and issue["reason"] == "no_data"
        assert issue["details"] == [
            {"symbol": "SH." + code, "failed": code.endswith("1"), "start": str(first), "end": str(first)}
            for code in CODES
        ]
        assert db.facts("daily_bar", "SELECT count(*) n FROM daily_bar").fetchone()["n"] == 5


def test_shared_status_day_and_missing_calendar(cfg, monkeypatch):
    """两市共享一次全市场查询。状态补齐的日历和停牌证据也用于日线。"""
    calls = []

    def fetch(call, ds, market, symbols, start, end, cache):
        call(None)
        if ds == "日历":
            for number in range(start.day, end.day + 1):
                day = start.replace(day=number)
                yield {"calendar_date": str(day), "is_open": day == DAY}
            return
        assert ds == "全市场交易状态"
        calls.append((start, end))
        for symbol in ["SZ.000001", *["SH." + code for code in CODES]]:
            yield {"security_id": symbol, "trade_date": str(start), "suspended": True}

    monkeypatch.setattr(engine.feeds, "baostock", fetch)
    monkeypatch.setattr(engine, "reserve", lambda *_: True)
    with cfg.db() as db:
        prepare(db, "baostock", ["交易状态", "日线"])
        db.execute("""INSERT INTO security_master(market,symbol,business_date,provider,identity_key,job_id,name,list_date)
            VALUES ('SZ','SZ.000001','2026-01-05','csv','sz',1,'深市样本','2026-01-02')""")
        configure(db, collection=Selection(
                source="baostock", exchanges=["SH", "SZ"], years=1, datasets=["交易状态", "日线"]
            ),
        )
        from guanlan.collection.plans import dispatch
        ids = dispatch(db, "close", "both", NOW, manual=True, initialize=True)
        assert len(ids) == 2
    assert jobs.run_one(cfg)
    assert jobs.run_one(cfg)
    assert calls == [(DAY, DAY)]
    with cfg.db() as db:
        job = db.execute("SELECT * FROM job WHERE id=%s", (ids[1],)).fetchone()
        assert job["state"] == "succeeded", job["result"]
        assert job["dataset_progress"][0]["skipped"] == 4
        assert db.facts("security_status", "SELECT count(*) n FROM security_status").fetchone()["n"] == 4


@pytest.mark.parametrize("source", ["eastmoney", "baostock"])
def test_initial_long_daily_range(cfg, monkeypatch, source):
    """十年连续历史只查一次，断点恢复时不得再覆盖已经入库的日期。"""
    from guanlan.collection import universe

    calls = []

    def fetch(q, *args):
        calls.append((q.symbols[0], q.start, q.end))
        for day in (q.start, DAY.replace(year=2021), q.end):
            yield {
                "security_id": q.symbols[0], "trade_date": str(day),
                "open": "10", "close": "10", "high": "10", "low": "10",
                "volume": "100", "adjust": "none",
            }

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    with cfg.db() as db:
        prepare(db, source, ["日线"])
        db.execute("UPDATE security_master SET list_date='2010-01-01'")
        configure(db, collection=Selection(
            source=source, exchanges=["SH"], years=10, datasets=["日线"]
        ))
        assert engine.enqueue(db, "close/日线", "long", "manual", initialize=True, now=NOW)
    assert jobs.run_one(cfg)
    assert calls == [("SH." + code, DAY.replace(year=2016), DAY) for code in CODES]
    with cfg.db() as db:
        assert db.facts("daily_bar", "SELECT count(*) n FROM daily_bar").fetchone()["n"] == 9
        gaps = universe.missing(db, "SH.600001", DAY, 10, True, {
            DAY - timedelta(days=i): True for i in range(3654)
        })
        assert gaps == []  # 已确认首尾，内部缺失交由质量核验。


def test_tencent_pacing_and_pages(cfg, monkeypatch):
    """数据库时隙覆盖每一页，取数前不额外等待固定秒数。"""
    from guanlan.market import routing
    from guanlan.market.contracts import RawDaily
    from guanlan.market.providers import tencent

    gates, calls = [], []

    def fetch(client, symbol, start, end):
        assert len(gates) == len(calls) + 1
        assert (end - start).days < 600
        calls.append((symbol, start, end))
        return RawDaily(symbol, "样本", "CNY", [[str(end), "1", "1", "1", "1"]])

    def reserve(db, vendor, rate):
        gates.append(vendor)
        return True

    monkeypatch.setattr(tencent, "primary", fetch)
    monkeypatch.setattr(routing, "sleep", lambda _: pytest.fail("重复限速"))
    monkeypatch.setattr(engine, "reserve", reserve)
    monkeypatch.setattr(engine.universe, "missing", lambda *_: [(DAY - timedelta(days=601), DAY)])
    with cfg.db() as db:
        prepare(db, "tencent", ["日线"])
        assert engine.enqueue(db, "close/日线", "paced", "manual", initialize=True, now=NOW)
    assert jobs.run_one(cfg)
    assert gates == ["tencent"] * 6
    for code in CODES:
        pages = sorted((lo, hi) for symbol, lo, hi in calls if symbol == "SH." + code)
        assert len(pages) == 2 and pages[0][1] + timedelta(days=1) == pages[1][0]
        assert pages[0][0] == DAY - timedelta(days=601) and pages[1][1] == DAY


def test_history_backup_can_return_to_primary(cfg, monkeypatch):
    """主源软退避期间若备用数据为空，本股仍可从主源取回且下一股恢复原顺序。"""
    from guanlan.collection import reliability

    now = 0
    calls = []

    def fetch(q, *args):
        nonlocal now
        code = int(q.symbols[0][-1])
        calls.append((code, q.provider))
        if q.provider == "eastmoney" and code <= 4:
            raise httpx.ReadTimeout("timeout")
        if q.provider == "baostock" and code == 5:
            return
        if code in (3, 4):
            now += 61
        yield {
            "security_id": q.symbols[0], "trade_date": str(q.end),
            "open": "10", "close": "10", "high": "10", "low": "10",
            "volume": "100", "adjust": "none",
        }

    monkeypatch.setattr(reliability, "monotonic", lambda: now)
    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    with cfg.db() as db:
        prepare(db, "auto", ["日线"])
        db.execute("""INSERT INTO security_master(
            market,symbol,business_date,provider,identity_key,job_id,name,list_date)
            SELECT 'SH','SH.'||i,'2026-01-05','csv',i::text,1,'样本','2026-01-02'
            FROM generate_series(600004,600006) i""")
        assert engine.enqueue(db, "close/日线", "adaptive", "manual", initialize=True, now=NOW)
    assert jobs.run_one(cfg)
    assert calls == [
        (i, provider) for i in range(1, 5) for provider in ("eastmoney", "baostock")
    ] + [(5, "baostock"), (5, "eastmoney"), (6, "eastmoney")]


def test_eligibility_batch(cfg):
    """仅明确的边界和当日停牌可以过滤，未知证券仍须补采。"""
    from datetime import date

    from guanlan.collection import closing

    members = [f"SH.{600000+i}" for i in range(100)]
    day = date(2026, 12, 30)
    calls = []

    def fetch(dataset):
        calls.append(dataset)
        if dataset == "证券":
            return [
                {"security_id": members[0], "list_date": "1999-11-10", "delist_date": str(day)},
                {"security_id": members[1], "list_date": "2026-12-31", "delist_date": None},
            ]
        return [
            {"security_id": members[2], "suspended": True, "trade_date": str(day)},
            {"security_id": members[3], "suspended": True, "trade_date": "2026-12-29"},
            {"security_id": members[4], "suspended": False, "trade_date": str(day)},
        ]

    _, skips = closing.eligibility(cfg, members, day, fetch, True)
    assert calls == ["证券", "交易状态"]
    assert skips == {members[0]: "delisted", members[1]: "not_listed", members[2]: "suspended"}

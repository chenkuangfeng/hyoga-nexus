"""仅用脱敏替身验证 Tushare 字段、额度及数据边界。"""

from datetime import date, timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from guanlan.collection import engine, licensed, tushare
from guanlan.collection.catalog import candidates
from guanlan.market.pacing import SourceError, reserve
from guanlan.research import probes
from guanlan.research.api import health

DAY = date(2026, 12, 30)
TOKEN = {"provider": "tushare_pro", "token": "offline"}


def fetch(ds, rows, market="SH", start=DAY):
    """按适配器请求的字段顺序返回本地样本，模拟官方 JSON 表格。"""

    def call(url, json):
        assert url == "https://api.tushare.pro" and json["token"] == "offline"
        assert json["api_name"] == tushare.APIS[ds]
        items = rows(json["params"]) if callable(rows) else rows
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {"fields": json["fields"].split(","), "items": items},
            },
        )

    symbols = (
        []
        if ds in ("证券", "日历", "指数")
        else ["BJ.920001" if market == "BJ" else "SH.600519"]
    )
    result = list(licensed.daily(call, ds, market, symbols, start, DAY, TOKEN.copy()))
    for row in result:
        engine.normalize(ds, market, row.copy())
    return result


def test_stock_units_and_scope():
    (row,) = fetch("估值", [["600519.SH", "20261230", 21, 3, 6, 1.5, 100, 80]])
    assert row["market_cap"] == "1000000" and row["float_cap"] == "800000"
    assert float(row["dividend_yield"]) == 0.015
    (row,) = fetch("复权因子", [["600519.SH", "20261230", 2.1]])
    assert row["factor"] == "2.1" and row["method"] == "tushare_adj_factor"
    (row,) = fetch("日线", [["920001.BJ", "20261230", 10, 13, 9, 12, 20, 45, 10, 20]], "BJ")
    assert row["previous_close"] == 10 and float(row["change_pct"]) == 0.2
    assert row["volume"] == "2000" and row["amount"] == "45000"
    (row,) = fetch(
        "股东户数",
        [
            ["600519.SH", "20261230", "20261230", 123],
            ["600519.SH", "20261231", "20261230", 456],
        ],
    )
    assert row["holders"] == 123
    for ds in tushare.APIS:
        assert "tushare_pro" not in candidates("auto", ds, "SH")
        assert candidates("tushare_pro", ds, "HK") == (
            ["tushare_pro"] if ds == "日线" else []
        )
    with pytest.raises(ValueError, match="identity"):
        fetch("复权因子", [["600000.SH", "20261230", 2.1]])


def test_public_identity_and_gaps():
    (row,) = fetch(
        "证券", [["600519.SH", "600519", "样本", "主板", "SSE", "20010827", "L"]]
    )
    assert row["valid_from"] == str(DAY) and row["list_date"] == "2001-08-27"
    (row,) = fetch("日历", [["SZSE", "20261230", "1", "20261229"]], "SZ")
    assert row["is_open"] and row["prev_trade_date"] == "2026-12-29"
    with pytest.raises(ValueError, match="incomplete"):
        fetch("日历", [["SSE", "20261230", 1, None]], start=DAY - timedelta(days=1))
    indices = fetch(
        "指数", lambda p: [[p["ts_code"], "20261230", 100, 105, 98, 102, 99, 345]], "SZ"
    )
    assert {r["index_id"] for r in indices} == {"SZ.399001", "SZ.399006"}
    assert all(r["amount"] == "345000" for r in indices)


@pytest.mark.parametrize("unit,seconds", [("分钟", 60), ("小时", 3600), ("天", 86400)])
def test_throttle(unit, seconds):
    def call(*args, **kwargs):
        return httpx.Response(
            200, json={"code": 40203, "msg": f"访问接口频率超限1次/{unit} 私密正文"}
        )

    with pytest.raises(tushare.Limited, match="^rate_limited$") as exc:
        list(licensed.daily(call, "估值", "SH", ["SH.600519"], DAY, DAY, TOKEN))
    assert exc.value.seconds == seconds


def test_quota_isolation(cfg, monkeypatch):
    from guanlan import jobs, schedules
    from guanlan.collection.catalog import Selection

    def reject(*args, **kwargs):
        return httpx.Response(
            200,
            request=httpx.Request("POST", "https://api.tushare.pro"),
            json={"code": 40203, "msg": "访问接口频率超限1次/小时"},
        )

    monkeypatch.setattr(licensed, "credential", lambda *args: "offline")
    monkeypatch.setattr(httpx.Client, "request", reject)
    with cfg.db() as db:
        schedules.update_task(
            db,
            "reports",
            collection=Selection(
                source="tushare_pro",
                datasets=["估值"],
                symbols=["SH.600519"],
                markets=["SH"],
                years=1,
            ),
        )
        assert jobs.run_schedule_now(db, "reports", "test")
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        assert "daily_basic" in health(db)["tushare_pro"]["cooldowns"]
        with pytest.raises(SourceError, match="rate_limited"):
            reserve(db, tushare.pace_key("tushare_pro", "估值"), 50)
        assert probes.probe(db, "tushare_pro", cfg)["status"] == "rate_limited"


def test_index_resume_on_hourly_limit(cfg, monkeypatch):
    """每次只允许一个指数成功，下一次从缺失代码接着取。"""
    from guanlan import jobs, schedules
    from guanlan.collection.catalog import Selection

    calls = []

    def request(self, method, url, json):
        params = json["params"]
        calls.append(params["ts_code"])
        payload = {"code": 40203, "msg": "频率超限1次/小时"}
        if len(calls) % 2:
            values = [params["ts_code"], params["end_date"], 10, 12, 9, 11, 10, 42]
            payload = {
                "code": 0,
                "data": {"fields": json["fields"].split(","), "items": [values]},
            }
        return httpx.Response(200, request=httpx.Request(method, url), json=payload)

    monkeypatch.setattr(licensed, "credential", lambda *args: "offline")
    monkeypatch.setattr(httpx.Client, "request", request)
    with cfg.db() as db:
        schedules.update_task(
            db,
            "prices",
            collection=Selection(source="tushare_pro", datasets=["指数"], years=1),
        )
    for n in range(2):
        with cfg.db() as db:
            db.execute("DELETE FROM source_cooldown")
            db.execute("DELETE FROM collection_pace")
            assert jobs.run_schedule_now(db, "prices", f"resume-{n}")
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            assert (
                db.execute("SELECT count(*) AS n FROM index_daily_bar").fetchone()["n"]
                == n + 1
            )
    assert calls[0] != calls[2] and calls[1] == calls[2]


def test_hk_currency_and_ten_year_window():
    """港股成交量与金额不放大，完整十年落入单次日线请求。"""
    calls = []

    def request(url, json):
        calls.append(json["api_name"])
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "fields": json["fields"].split(","),
                    "items": [["00700.HK", "20261230", 10, 12, 8, 11, 123, 1500]],
                },
            },
        )

    rows = list(
        tushare.extract(
            request, "日线", "HK", ["HK.00700"], DAY.replace(year=2016), DAY, TOKEN
        )
    )
    assert calls == ["hk_daily"]
    assert rows[0]["volume"] == "123" and rows[0]["amount"] == "1500"
    engine.normalize("日线", "HK", rows[0])
    assert tushare.pace_key("tushare_pro", "日线", "HK") == "tushare_pro:hk_daily"


def configure(cfg):
    """为隔离库写入加密测试凭据。"""
    with cfg.db() as db:
        db.execute(
            "INSERT INTO provider_secret VALUES ('tushare_pro',%s)",
            (Fernet(cfg.master_key.get_secret_value()).encrypt(b"test-secret"),),
        )


@pytest.mark.parametrize("limited", [False, True])
def test_priority_snapshot(cfg, monkeypatch, limited):
    """日期截面跨批次复用，超出授权证券不入库，缺项和限频转给原批量来源。"""
    from guanlan.collection import closing
    from test_closing import execute, prepare, quote

    calls = []
    monkeypatch.setattr(closing, "SIZE", 2)

    def request(self, method, url, **kwargs):
        if "tushare" in url:
            body = kwargs["json"]
            assert body["params"] == {"trade_date": "20260108"}
            calls.append("daily")
            data = (
                {"code": 40203, "msg": "频率超限1次/小时"}
                if limited
                else {
                    "code": 0,
                    "data": {
                        "fields": body["fields"].split(","),
                        "items": [
                            [code + ".SH", "20260108", 10, 12, 8, 11, 10, 20, 10, 10]
                            for code in ("600001", "600002", "600099")
                        ],
                    },
                }
            )
        elif "ulist.np" in url:
            calls.append("batch")
            data = {"data": {"diff": [quote("600001"), quote("600002")]}}
        else:
            code = kwargs["params"]["secid"].split(".")[1]
            calls.append(code)
            data = {
                "data": {
                    "code": code,
                    "market": 1,
                    "klines": ["2026-01-08,10,11,12,10,80,85000,20,10,1,1"],
                }
            }
        return httpx.Response(200, request=httpx.Request(method, url), json=data)

    configure(cfg)
    monkeypatch.setattr(engine.CollectionClient, "request", request)
    with cfg.db() as db:
        prepare(db, "auto", ["日线"])
    job = execute(cfg, "snapshot")
    assert calls == (["daily", "batch", "600003"] if limited else ["daily", "600003"])
    assert "test-secret" not in str(job)
    with cfg.db() as db:
        rows = db.facts(
            "daily_bar", "SELECT symbol,provider FROM daily_bar ORDER BY symbol"
        ).fetchall()
        assert len(rows) == 3 and rows[-1]["symbol"] == "SH.600003"
        assert rows[0]["provider"] == ("eastmoney" if limited else "tushare_pro")
        assert rows[-1]["provider"] == "eastmoney"


def test_auto_history_partial(cfg, monkeypatch):
    """主源已有两天时，只向备用源请求中间一个已知开市日。"""
    from guanlan import jobs
    from test_closing import NOW, prepare

    calls = []
    configure(cfg)

    def request(self, method, url, **kwargs):
        if "tushare" in url:
            body = kwargs["json"]
            code = body["params"]["ts_code"]
            calls.append(("primary", code))
            data = {
                "code": 0,
                "data": {
                    "fields": body["fields"].split(","),
                    "items": [
                        [code, d, 10, 12, 8, 11, 10, 20, 10, 10]
                        for d in ("20260106", "20260108")
                    ],
                },
            }
        else:
            params = kwargs["params"]
            code = params["secid"].split(".")[1]
            calls.append((params["beg"], params["end"]))
            data = {
                "data": {
                    "code": code,
                    "market": 1,
                    "klines": ["2026-01-07,10,11,12,10,80,85000,20,10,1,1"],
                }
            }
        return httpx.Response(200, request=httpx.Request(method, url), json=data)

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    monkeypatch.setattr(engine, "reserve", lambda *_: True)
    with cfg.db() as db:
        prepare(db, "auto", ["日线"])
        db.execute("""INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
            SELECT 'SH',d,d,'csv',d::text,1,true FROM generate_series(
                '2026-01-06'::date,'2026-01-07'::date,'1 day'::interval) d""")
        assert engine.enqueue(
            db, "universe", "history", "manual", initialize=True, now=NOW
        )
    assert jobs.run_one(cfg)
    assert calls[1::2] == [("20260107", "20260107")] * 3
    with cfg.db() as db:
        rows = db.facts(
            "daily_bar", "SELECT provider,count(*) n FROM daily_bar GROUP BY provider"
        ).fetchall()
        assert {r["provider"]: r["n"] for r in rows} == {
            "tushare_pro": 6,
            "eastmoney": 3,
        }


def test_batch_identity():
    """跨市场行保留真实代码；日期错误和重复代码拒绝整页。"""

    def read(codes, day="20261230"):
        def call(url, json):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "fields": json["fields"].split(","),
                        "items": [[code, day, 2.0] for code in codes],
                    },
                },
            )

        return tushare.snapshot(call, "offline", "复权因子", DAY)

    assert set(read(["000001.SZ", "600000.SH"])) == {"SZ.000001", "SH.600000"}
    with pytest.raises(ValueError, match="identity"):
        read(["000001.SZ", "000001.SZ"])
    with pytest.raises(ValueError, match="identity"):
        read(["000001.SZ"], "20261229")


def test_route_visibility(cfg):
    """未配置和已停用时预览都不能优先使用授权来源，显式来源不变。"""
    from guanlan.collection.query import catalog

    with cfg.db() as db:
        assert "tushare_pro" not in catalog(db)["auto_routes"]["日线"]["SH"]
    configure(cfg)
    with cfg.db() as db:
        routes = catalog(db)["auto_routes"]
        assert routes["日线"]["HK"][0] == "tushare_pro"
        assert routes["日历"]["SH"][0] == "tushare_pro"
        assert routes["技术指标"]["SH"] == ["local"]
        assert "tushare_pro" not in routes["龙虎榜"]["SH"]
        assert candidates("eastmoney", "日线", "SH", prefer_tushare=True) == [
            "eastmoney"
        ]
        db.execute(
            """UPDATE collection_sources SET options='{"disabled":["tushare_pro"]}'"""
        )
        assert "tushare_pro" not in catalog(db)["auto_routes"]["日线"]["SH"]


def test_market_metrics_snapshot(cfg, monkeypatch):
    """估值及复权因子各使用一次授权日期查询，复权方法独立存储。"""
    from test_closing import execute, prepare

    calls = []
    configure(cfg)

    def request(self, method, url, **kwargs):
        body = kwargs["json"]
        api = body["api_name"]
        calls.append(api)
        assert body["params"] == {"trade_date": "20260108"}
        values = {
            "adj_factor": [1.25],
            "daily_basic": [23, 1, 5, 2, 100, 80],
            "daily": [10, 12, 8, 11, 100, 20, 10, 10],
        }[api]
        return httpx.Response(
            200,
            request=httpx.Request(method, url),
            json={
                "code": 0,
                "data": {
                    "fields": body["fields"].split(","),
                    "items": [
                        [f"60000{i}.SH", "20260108", *values] for i in range(1, 4)
                    ],
                },
            },
        )

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    with cfg.db() as db:
        prepare(db, "auto", ["日线", "估值", "复权因子"])
    execute(cfg, "metrics")
    assert sorted(calls) == ["adj_factor", "daily", "daily_basic"]
    with cfg.db() as db:
        assert (
            db.execute(
                "SELECT count(*) n FROM adjust_factor WHERE method='tushare_adj_factor'"
            ).fetchone()["n"]
            == 3
        )
        assert (
            db.facts(
                "valuation_daily",
                "SELECT count(*) n FROM valuation_daily WHERE market_cap=1000000",
            ).fetchone()["n"]
            == 3
        )


def test_multi_valuation_preserves_current(cfg, monkeypatch):
    """多股只取一次估值截面，备用历史范围不覆盖当日。"""
    from guanlan import jobs, schedules
    from guanlan.collection.catalog import Selection
    from test_closing import NOW

    configure(cfg)
    calls = []

    def request(self, method, url, **kwargs):
        body = kwargs["json"]
        calls.append(body["api_name"])
        return httpx.Response(
            200,
            request=httpx.Request(method, url),
            json={
                "code": 0,
                "data": {
                    "fields": body["fields"].split(","),
                    "items": [
                        [f"60000{i}.SH", "20260108", 23, 1, 5, 2, 100, 80]
                        for i in (1, 2)
                    ],
                },
            },
        )

    def backup(q, *args):
        calls.append((q.provider, q.end))
        yield {
            "security_id": q.symbols[0],
            "trade_date": str(q.end),
            "basis": "TTM/MRQ",
            "pe": 18,
        }

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    monkeypatch.setattr(engine.Fetcher, "extract_data", staticmethod(backup))
    with cfg.db() as db:
        schedules.update_task(
            db,
            "reports",
            collection=Selection(
                source="auto",
                datasets=["估值"],
                symbols=["SH.600001", "SH.600002"],
                markets=["SH"],
                years=1,
            ),
        )
        assert engine.enqueue(db, "reports", "mixed", "manual", now=NOW)
    assert jobs.run_one(cfg)
    assert calls == [
        "daily_basic",
        ("eastmoney", NOW.date() - timedelta(days=1)),
        ("eastmoney", NOW.date() - timedelta(days=1)),
    ]
    with cfg.db() as db:
        rows = db.facts(
            "valuation_daily",
            "SELECT provider,count(*) n FROM valuation_daily GROUP BY provider",
        ).fetchall()
        assert {r["provider"]: r["n"] for r in rows} == {
            "tushare_pro": 2,
            "eastmoney": 2,
        }


def test_stock_basic_shared(monkeypatch):
    """各交易所共用一份名录且按代码隔离。"""
    calls = []

    def query(call, token, dataset, params):
        calls.append(params)
        for code, exchange in (("600000.SH", "SSE"), ("000001.SZ", "SZSE")):
            yield {"ts_code": code, "exchange": exchange, "symbol": code[:6], "market": "主板",
                       "name": "样本", "list_date": "20251201", "list_status": "L"}

    monkeypatch.setattr(tushare, "_query", query)
    cache = TOKEN.copy()
    for market in ("SH", "SZ"):
        rows = list(tushare.extract(None, "证券", market, [], DAY, DAY, cache))
        assert len(rows) == 1 and rows[0]["exchange"] == market
    assert calls == [{"list_status": "L"}]


def test_close_skip_without_fallback(cfg, monkeypatch):
    """退市、当日停牌与一只可交易证券同批时，不应为前两只请求备用源。"""
    from guanlan import jobs
    from guanlan.collection import closing, feeds
    from test_closing import NOW, prepare

    configure(cfg)
    monkeypatch.setattr(closing, "MIN_SCOPE", 2)
    calls = []

    def auxiliary(call, ds, market, symbols, start, end, cache):
        calls.append(ds)
        if ds == "证券":
            yield {"security_id": "SH.600001", "list_date": "2020-01-01", "delist_date": "2026-01-07"}
        else:
            yield {"security_id": "SH.600002", "trade_date": str(end), "suspended": True}

    def request(self, method, url, **kwargs):
        body = kwargs["json"]
        calls.append(body["api_name"])
        return httpx.Response(200, request=httpx.Request(method, url), json={
            "code": 0, "data": {"fields": body["fields"].split(","),
            "items": [["600003.SH", "20260108", 10, 12, 8, 11, 10, 20, 10, 10]]}})

    monkeypatch.setattr(feeds, "baostock", auxiliary)
    monkeypatch.setattr(engine.CollectionClient, "request", request)
    with cfg.db() as db:
        prepare(db, "auto", ["日线"])
        db.execute("UPDATE security_master SET list_date=NULL")
        assert engine.enqueue(db, "universe", "skip", "manual", operation="incremental", now=NOW)
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        job = db.execute("SELECT * FROM job WHERE request_key='skip'").fetchone()
    assert job["state"] == "succeeded", job["result"]
    assert job["dataset_progress"][0]["skip_reasons"] == {"delisted": 1, "suspended": 1}
    assert calls == ["证券", "全市场交易状态", "daily"]

"""仅用脱敏替身验证 Tushare 字段、额度及数据边界。"""

from datetime import date, timedelta

import httpx
import pytest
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
    result = list(licensed.daily(call, ds, market, symbols, start, DAY, TOKEN))
    for row in result:
        engine.normalize(ds, market, row.copy())
    return result


def test_stock_units_and_scope():
    (row,) = fetch("估值", [["600519.SH", "20261230", 21, 3, 6, 1.5, 100, 80]])
    assert row["market_cap"] == "1000000" and row["float_cap"] == "800000"
    assert float(row["dividend_yield"]) == 0.015
    (row,) = fetch("复权因子", [["600519.SH", "20261230", 2.1]])
    assert row["factor"] == "2.1" and row["method"] == "tushare_adj_factor"
    (row,) = fetch("日线", [["920001.BJ", "20261230", 10, 13, 9, 12, 20, 45]], "BJ")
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
        assert candidates("tushare_pro", ds, "HK") == []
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

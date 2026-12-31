"""全市场历史按日截面、上市边界、授权和并发隔离。"""

from datetime import timedelta

import httpx
import pytest
from guanlan import jobs
from guanlan.collection import daily_history, engine
from test_closing import CODES, DAY, NOW, prepare
from test_tushare import configure


@pytest.mark.parametrize("legacy", [True, False])
def test_history_slices(cfg, monkeypatch, legacy):
    """三只股票重叠日期每个交易日只请求一次，重复初始化不再请求行情。"""
    configure(cfg)
    monkeypatch.setattr(daily_history, "MINIMUM", 2)
    monkeypatch.setattr(engine, "reserve", lambda *_: True)
    calls = []

    def request(self, method, url, **kwargs):
        body = kwargs["json"]
        assert body["api_name"] == "daily"
        day = body["params"]["trade_date"]
        calls.append(day)
        rows = [
            [code + ".SH", day, 10, 12, 8, 11, 10, 20] for code in CODES + ["600099"]
        ]
        return httpx.Response(
            200,
            request=httpx.Request(method, url),
            json={
                "code": 0,
                "data": {"fields": body["fields"].split(","), "items": rows},
            },
        )

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    with cfg.db() as db:
        prepare(db, "auto", ["日线"])
        db.execute("""INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
        VALUES('SH','2026-01-07','2026-01-07','csv','b',1,true);
        UPDATE security_master SET list_date='2026-01-08' WHERE symbol='SH.600003'""")
    for i in range(2):
        with cfg.db() as db:
            jid = engine.enqueue(
                db, "universe", f"test-{i}", "manual", initialize=legacy, operation=None if legacy else "history", now=NOW
            )
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            job = db.execute(
                "SELECT state,result FROM job WHERE id=%s", (jid,)
            ).fetchone()
            assert job["state"] == "succeeded", job
            assert len(job["result"]) == 3
            assert sum(it["received"] for it in job["result"]) == (5 if not i else 0)
            assert (
                db.facts("daily_bar", "SELECT count(*) n FROM daily_bar").fetchone()[
                    "n"
                ]
                == 5
            )
    assert calls == ["20260108", "20260107"]


def test_bounds():
    def call(url, json):
        status = json["params"]["list_status"]
        data = (
            [
                [
                    "600001.SH",
                    "600001",
                    "测试",
                    "主板",
                    "SSE",
                    "20180101",
                    status,
                    "20200101",
                ]
            ]
            if status == "D"
            else []
        )
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {"fields": json["fields"].split(","), "items": data},
            },
        )

    found = {}
    daily_history.bounds(call, "sample", ["SH.600001", "SH.600002"], found)
    assert str(found["SH.600001"][1]) == "2020-01-01"
    assert "SH.600002" not in found
    assert daily_history.ranges(0b1001, DAY, 0b1101) == [
        (DAY, DAY),
        (DAY + timedelta(days=3), DAY + timedelta(days=3)),
    ]
    assert daily_history.ranges(0b1001, DAY, 0b1001) == [(DAY, DAY + timedelta(days=3))]


def test_disjoint_claim(cfg):
    with cfg.db() as db:
        prepare(db, "auto", ["日线"])
        jid = engine.enqueue(
            db, "universe", "history", "manual", initialize=True, now=NOW
        )
        assert jobs.claim(db)["id"] == jid
        db.execute("""INSERT INTO job(kind,schedule_code,request_key,payload)
            VALUES ('collection','prices','same','{"selection":{"datasets":["日线"]}}'),
            ('collection','flows','boards','{"selection":{"datasets":["龙虎榜","席位"]}}')""")
        assert jobs.claim(db)["schedule_code"] == "flows"
        assert jobs.claim(db) is None

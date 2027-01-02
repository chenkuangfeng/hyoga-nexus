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
    """三只股票每天只请求一次截面，过滤上市前日期，重复初始化不再请求行情。"""
    configure(cfg)
    monkeypatch.setattr(daily_history, "MINIMUM", 2)
    monkeypatch.setattr(engine, "reserve", lambda *_: True)
    calls = []

    def request(self, method, url, **kwargs):
        body = kwargs["json"]
        assert body["api_name"] == "daily"
        params = body["params"]
        calls.append(params)
        rows = [
            [code + ".SH", day, 10, 12, 8, 11, 10, 20, 10, 10]
            for code in CODES
            for day in [params["trade_date"]]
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
        VALUES('SH','2026-01-06','2026-01-06','csv','c',1,true),('SH','2026-01-07','2026-01-07','csv','b',1,true);
        UPDATE security_master SET list_date='2026-01-07' WHERE symbol='SH.600003'""")
    for i, (covered, received) in enumerate(((0, 8), (3, 0), (0, 3))):
        with cfg.db() as db:
            if i == 2:
                db.execute("""INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
                VALUES ('SH','2026-01-09','2026-01-09','csv','d',1,true)""")
            jid = engine.enqueue(
                db,
                "universe",
                f"test-{i}",
                "manual",
                initialize=legacy,
                operation=None if legacy else "history",
                now=NOW + timedelta(days=int(i == 2)),
            )
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            job = db.execute(
                "SELECT state,result,dataset_progress FROM job WHERE id=%s", (jid,)
            ).fetchone()
            assert job["state"] == "succeeded", job
            metric = job["dataset_progress"][0]
            assert metric["daily_covered"] == covered
            assert metric["daily_filled"] == 3 - covered
            assert len(job["result"]) == 3
            assert sum(it["received"] for it in job["result"]) == received
            assert db.facts("daily_bar", "SELECT count(*) n FROM daily_bar").fetchone()[
                "n"
            ] == (11 if i == 2 else 8)
    assert calls == [
        {"trade_date": day} for day in ("20260108", "20260107", "20260106", "20260109")
    ]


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


def test_daily_batch_setting(monkeypatch):
    """配置只限制股票数，五年区间的行数预算仍然有效，单日与港股不参与。"""
    from guanlan.config import Settings
    from pydantic import ValidationError

    monkeypatch.setenv("GUANLAN_DATABASE_URL", "postgresql://example")
    monkeypatch.delenv("GUANLAN_TUSHARE_DAILY_BATCH_SIZE", raising=False)
    assert Settings(_env_file=None).tushare_daily_batch_size == 32
    monkeypatch.setenv("GUANLAN_TUSHARE_DAILY_BATCH_SIZE", "2")
    size = Settings(_env_file=None).tushare_daily_batch_size
    needs = {f"SH.{600000 + i}": 3 for i in range(9)}
    needs.update({"SZ.000001": 3, "SZ.000002": 1, "HK.00700": 3})
    assert [len(g) for g, _, _ in daily_history.stock_groups(needs, DAY, size)] == [
        2,
        2,
        2,
        2,
        1,
        1,
    ]
    long = {s: 1 | (1 << 1825) for s in needs if s.startswith("SH")}
    assert [len(g) for g, _, _ in daily_history.stock_groups(long, DAY, 32)] == [
        4,
        4,
        1,
    ]
    monkeypatch.setenv("GUANLAN_TUSHARE_DAILY_BATCH_SIZE", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize("error", ["code", "day", "duplicate", "incomplete"])
def test_range_rejects_invalid_batch(error):
    """多股响应必须属于本组且日期有效，拒绝截断和重复主键。"""
    from guanlan.collection import tushare

    def request(url, json):
        row = ["600001.SH", "20260108", 10, 12, 8, 11, 10, 20, 10, 10]
        if error == "code":
            row[0] = "600099.SH"
        if error == "day":
            row[1] = "20260109"
        data = {
            "fields": json["fields"].split(","),
            "items": [row, row] if error == "duplicate" else [row],
            "has_more": error == "incomplete",
        }
        return httpx.Response(200, json={"code": 0, "data": data})

    with pytest.raises(
        ValueError, match="incomplete" if error == "incomplete" else "identity"
    ):
        tushare.daily_range(
            request, "fixture", ["SH.600001", "SH.600002"], DAY - timedelta(days=1), DAY
        )

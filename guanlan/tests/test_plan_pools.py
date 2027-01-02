"""本地样本验证动态授权、调度、补齐与研究设置。"""

from plan_data import configure
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from guanlan import jobs
from guanlan.api import create_app
from guanlan.collection import engine, pools, query
from guanlan.collection.catalog import Selection
from guanlan.market.windows import ZONE
from psycopg.types.json import Jsonb
from pydantic import ValidationError
from test_dragon import seed


def test_bounds():
    for rule in [
        {"scope": "stocks"},
        {"scope": "stocks", "stocks": ["bad"]},
        {"scope": "board"},
        {"scope": "all"},
        {"scope": "mix"},
        {"scope": "mix", "pools": ["dragon", "dragon"]},
        {"scope": "mix", "pools": ["picks"], "pick_days": 0},
        {"scope": "mix", "pools": ["dragon"], "dragon_days": -1},
    ]:
        with pytest.raises(ValidationError):
            Selection(source="auto", datasets=["日线"], years=1, rules={"日线": rule})


def test_dynamic(cfg, monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("已覆盖的股票不应出站")

    monkeypatch.setattr(engine.CollectionClient, "request", no_network)
    now = datetime.now(ZONE).replace(hour=17, minute=1)
    day = now.date()
    with cfg.db() as db:
        seed(db, day)
        assert len(pools.events(db, day)[0]["SH.600001"]) == 5
        plan = Selection(
            source="auto",
            datasets=["技术指标", "日线"],
            years=3,
            rules={
                "日线": {"scope": "dragon", "source": "tencent", "years": 1},
                "技术指标": {"scope": "dragon"},
            },
        )
        configure(db, collection=plan, enabled=True)
        assert query.browse_scope(db, "日线", "", None, None, 1)["symbols"] == [
            "SH.600001"
        ]
        assert pools.estimate(db, plan.model_dump(), day)["日线"]["stocks"] == 1
        pools.follow_today(db, now, {"close": True})
        task = db.execute("SELECT * FROM job WHERE dataset_key='close/日线'").fetchone()
        assert task["payload"]["daily_end"] == str(day)
        assert task["payload"]["resolved"] == [
            ["日线", "SH", ["SH.600001"]],
        ]
        tech = db.execute("SELECT payload FROM job WHERE dataset_key='close/技术指标'").fetchone()
        assert tech["payload"]["resolved"] == [
            ["技术指标", "SH", ["SH.600001"]],
        ]
        db.execute("UPDATE job SET state='cancelled' WHERE state='queued'")
        pools.follow_today(db, now, {"close": True})
        assert (
            db.execute(
                "SELECT count(*) n FROM job WHERE dataset_key='close/日线'"
            ).fetchone()["n"]
            == 1
        )
        job = engine.enqueue(db, "close/日线", "test-day", "manual", fill="日线", now=now)
        payload = db.execute("SELECT payload FROM job WHERE id=%s", (job,)).fetchone()[
            "payload"
        ]
        assert "windows" not in payload
        assert payload["resolved"] == [["日线", "SH", ["SH.600001"]]]
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        result = db.execute("SELECT result FROM job WHERE id=%s", (job,)).fetchone()[
            "result"
        ]
        assert len(result) == 1 and result[0]["skipped"] == "covered"
        job = engine.enqueue(db, "close/技术指标", "test-tech", "manual", fill="技术指标", now=now
        )
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        task = db.execute("SELECT * FROM job WHERE id=%s", (job,)).fetchone()
        assert task["state"] == "succeeded", task["result"]
        for age, settled in [(9, True), (10, True), (30, False)]:
            db.execute(
                """INSERT INTO dragon_report(market,day,edition,payload,settlement)
                VALUES('SH',%s,'18:00',%s,%s)""",
                (
                    day - timedelta(days=age),
                    Jsonb({"selected": [{"symbol": f"SH.{600000 + age}"}]}),
                    Jsonb([]) if settled else None,
                ),
            )
        assert pools.events(db, day)[1] == {"SH.600030"}
        plan.rules["日线"].scope = "union"
        groups, _ = pools.resolve(
            db, plan.model_dump(), ["SH.600001", "SH.600002"], day
        )
        assert groups[-1][2] == ["SH.600001", "SH.600002", "SH.600030"]
        plan.rules["日线"].scope = "board"
        plan.rules["日线"].board = "空板块"
        groups, _ = pools.resolve(db, plan.model_dump(), ["SH.600001"], day)
        assert not any(ds == "日线" for ds, _, _ in groups)


def test_independent_pool_windows(cfg):
    """跨休市日验证两个窗口独立、去重、可选的未结算跟踪和定时补采。"""
    now = datetime.now(ZONE).replace(hour=18, minute=20)
    day = now.date()
    with cfg.db() as db:
        seed(db, day)
        db.execute(
            "UPDATE trade_calendar SET is_open=false WHERE business_date=%s",
            (day - timedelta(days=2),),
        )
        for age, settled in [(0, False), (5, True), (6, False)]:
            db.execute(
                """INSERT INTO dragon_report(market,day,edition,payload,settlement)
                 VALUES('SH',%s,'18:00',%s,%s)""",
                (
                    day - timedelta(days=age),
                    Jsonb({"selected": [{"symbol": f"SH.{600010 + age}"}]}),
                    Jsonb([]) if settled else None,
                ),
            )
        listed, picks = pools.events(db, day, None, 5, 5, False)
        assert len(listed["SH.600001"]) == 5
        assert min(listed["SH.600001"]) == day - timedelta(days=5)
        assert picks == {"SH.600010", "SH.600015"}
        plan = Selection(
            source="auto",
            years=3,
            datasets=["日线", "技术指标"],
            rules={
                "日线": {
                    "scope": "mix",
                    "pools": ["watch", "dragon", "picks"],
                    "dragon_days": 5,
                    "pick_days": 5,
                },
                "技术指标": {"scope": "mix", "pools": ["picks"], "pick_days": 2},
            },
        )
        watch = ["SH.600001", "SH.600002", "SH.600010"]
        targets, _ = pools.resolve(db, plan.model_dump(), watch, day)
        assert targets == [
            ("日线", "SH", ["SH.600001", "SH.600002", "SH.600010", "SH.600015"]),
            ("技术指标", "SH", ["SH.600010", "SH.600015"]),
        ]
        assert pools.events(db, day, None, 0, 0, True) == (
            {},
            {"SH.600010", "SH.600016"},
        )
        assert pools.events(db, day, None, 5, 0, False)[1] == set()
        assert "pick_days" not in plan.model_dump()["rules"]["技术指标"]
        db.execute("UPDATE collection_settings SET pick_days=2")
        assert len(pools.events(db, day, dragon_days=3)[0]["SH.600001"]) == 3
        legacy = plan.model_dump()
        legacy["rules"]["技术指标"]["pick_days"] = 10
        assert pools.estimate(db, legacy, day)["技术指标"]["stocks"] == 1
        assert pools.estimate(db, legacy, day)["日线"]["stocks"] == 2
        configure(db, collection=plan, enabled=True)
        pools.follow_today(db, now, {"close": True})
        job = db.execute(
            "SELECT payload FROM job WHERE dataset_key='close/日线'"
        ).fetchone()
        assert job["payload"]["resolved"] == [
            ["日线", "SH", ["SH.600001", "SH.600010"]],
        ]
        tech = db.execute("SELECT payload FROM job WHERE dataset_key='close/技术指标'").fetchone()
        assert tech["payload"]["resolved"] == [
            ["技术指标", "SH", ["SH.600010"]],
        ]


def test_global_windows(cfg):
    path = "global-settings/pools"
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        values = {"pick_days": 3}
        assert c.get(path).status_code == 401
        assert c.put(path, json=values).status_code == 401
        assert c.post("login", json={"password": "test-password"}).is_success
        assert c.get(path).json() == {"pick_days": 5}
        assert c.put(path, json={**values, "dragon_days": 8}).status_code == 422
        assert c.put(path, json=values).is_success
        for invalid in [0, -1, 1.5, True]:
            assert c.put(path, json={**values, "pick_days": invalid}).is_client_error
        assert c.get(path).json() == values


def test_plan_diagnostics_fill(cfg):
    day = datetime.now(ZONE).date()
    with cfg.db() as db:
        seed(db, day)
        for age in (0, 7):
            db.execute(
                "INSERT INTO dragon_report(market,day,edition,payload) VALUES('SH',%s,'18:00',%s)",
                (
                    day - timedelta(days=age),
                    Jsonb({"selected": [{"symbol": f"SH.{600010 + age}"}]}),
                ),
            )
        configure(db, collection=Selection(
                source="auto",
                years=3,
                datasets=["日线", "分钟"],
                rules={
                    "日线": {"scope": "mix", "pools": ["dragon", "picks"], "years": 1}
                },
            ),
            enabled=True,
        )
    path = "plans/close/diagnostics"
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers.update({"X-Guanlan": "1", "Idempotency-Key": "fill-daily"})
        assert c.get(path).status_code == 401
        assert c.post("login", json={"password": "test-password"}).is_success
        report = c.get(path).json()
        rows = report["rows"]
        snapshot = report["snapshot"]
        assert not any(r["dataset"] == "分钟" for r in rows)
        daily = next(r for r in rows if r["dataset"] == "日线")
        assert daily["scope"] == "龙虎榜近 5 个交易日 + 每日精选近 5 个交易日 · 1 年"
        assert (
            c.post(path + "?fill=分钟", json=snapshot).status_code == 409
        )
        assert (
            c.post(path + "?fill=港股分钟", json=snapshot).status_code == 409
        )
        assert c.post(path + "?fill=日线", json={}).status_code == 409
        result = c.post(path + "?fill=日线", json=snapshot)
        assert result.status_code == 202, result.text
        with cfg.db() as db:
            payload = db.execute(
                "SELECT payload FROM job WHERE id=%s", (result.json()["ids"][0],)
            ).fetchone()["payload"]
            assert payload["plan_code"] == "close"
            assert payload["operation"] == "history"
            assert payload["selection"]["datasets"] == ["日线"]
            assert payload["resolved"] == [["日线", "SH", ["SH.600001", "SH.600010"]]]


def test_market_scope(cfg):
    """本地名录按来源过滤，空名录不退回自选，派发只冻结当时有效的股票。"""
    from guanlan.collection.diagnostics import scope_label

    now = datetime.now(ZONE)
    day = now.date()
    plan = Selection(
        source="auto",
        years=1,
        datasets=["分钟", "港股分钟"],
        rules={ds: {"scope": "market"} for ds in ("分钟", "港股分钟")},
    )
    data = plan.model_dump()
    for rule in (
        {"scope": "market", "pools": ["watch"]},
        {"scope": "market", "stocks": ["SH.600001"]},
    ):
        with pytest.raises(ValidationError):
            Selection(source="auto", years=1, datasets=["分钟"], rules={"分钟": rule})
    with cfg.db() as db:
        assert pools.resolve(db, data, ["SH.600001"], day)[0] == []
        db.execute("""INSERT INTO job(kind,request_key,payload,state)
            VALUES ('collection','sample','{}','succeeded')""")
        for symbol, listed, delisted in [
            ("SH.600002", day, None),
            ("HK.00700", day, None),
            ("HK.01234", day, day),
            ("SZ.000001", day + timedelta(days=1), None),
        ]:
            db.execute(
                """INSERT INTO security_master
                (market,symbol,business_date,provider,identity_key,job_id,name,list_date,delist_date)
                VALUES (%s,%s,%s,'csv',%s,1,'样本',%s,%s)""",
                (symbol[:2], symbol, day, symbol, listed, delisted),
            )
        assert scope_label(data, "分钟", {}) == "全市场 · 1 年"
        assert pools.estimate(db, data, day)["港股分钟"]["stocks"] == 1
        configure(db, collection=plan)
        assert query.browse_scope(db, "港股分钟", "", None, None, 1)["symbols"] == [
            "HK.00700"
        ]
        for ds, market, symbol in (("分钟","SH","SH.600002"), ("港股分钟","HK","HK.00700")):
            job = engine.enqueue(db, f"live/{ds}", f"market-test-{ds}", "manual", now=now)
            payload = db.execute("SELECT payload FROM job WHERE id=%s", (job,)).fetchone()["payload"]
            assert payload["resolved"] == [[ds,market,[symbol]]]

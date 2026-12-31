"""本地样本验证动态授权、调度、补齐与研究设置。"""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from guanlan import jobs, schedules
from guanlan.api import create_app
from guanlan.collection import engine, pools, query
from guanlan.collection.catalog import Selection
from guanlan.dragon.service import tick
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
        schedules.update_task(db, "prices", collection=plan, enabled=True)
        assert query.browse_scope(db, "日线", "", None, None, 1)["symbols"] == [
            "SH.600001"
        ]
        assert pools.estimate(db, plan.model_dump(), day)["日线"]["stocks"] == 1
        pools.follow_today(db, now)
        task = db.execute("SELECT * FROM job WHERE schedule_code='prices'").fetchone()
        assert task["payload"]["daily_end"] == str(day)
        assert task["payload"]["resolved"] == [
            ["技术指标", "SH", ["SH.600001"]],
            ["日线", "SH", ["SH.600001"]],
        ]
        db.execute("UPDATE job SET state='cancelled' WHERE id=%s", (task["id"],))
        pools.follow_today(db, now)
        assert (
            db.execute(
                "SELECT count(*) n FROM job WHERE schedule_code='prices'"
            ).fetchone()["n"]
            == 1
        )
        job = engine.enqueue(db, "prices", "test-day", "manual", fill="日线", now=now)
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
        job = engine.enqueue(
            db, "prices", "test-tech", "manual", fill="技术指标", now=now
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


def test_research_plans(cfg):
    now = datetime.now(ZONE).replace(hour=18)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        assert c.get("dragon/plans").status_code == 401
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        assert len(c.get("dragon/plans").json()["plans"]) == 2
        assert c.put("dragon/plans/daily", json={"enabled": False}).is_success
        assert c.put(
            "dragon/plans/evaluation", json={"enabled": True, "weekday": now.weekday()}
        ).is_success
        tick(cfg, now)
        tick(cfg, now)
        logs = c.get("dragon/plans").json()["logs"]
        assert len(logs) == 3 and all(
            r["code"] == "evaluation" and r["state"] == "完成" for r in logs
        )


def test_daily_restart_failure_isolation(cfg, local_plan):
    """18:15 后启动，补充版和结算失败不撤销主版，下一分钟仅重试缺版。"""
    from guanlan.dragon.plans import run_due
    from guanlan.dragon.service import publish, refresh

    now = datetime.now(ZONE).replace(hour=19, minute=1)
    with cfg.db() as db:
        assert engine.enqueue(db, "reference", "calendar", "manual")
    assert jobs.run_one(cfg)
    calls = []

    def fail_supplement(source, edition):
        calls.append(edition)
        publish(source, edition)
        if edition == "18:15":
            source.db.execute("SELECT 1/0")

    def fail_refresh(source, after):
        raise ValueError("private detail")

    run_due(cfg, now, fail_supplement, fail_refresh)
    with cfg.db() as db:
        row = db.execute(
            "SELECT state,detail FROM dragon_run WHERE market='SH'"
        ).fetchone()
        assert row["state"] == "失败"
        assert "发布 18:15 · DivisionByZero" in row["detail"]
        assert "竞价与结算 · ValueError" in row["detail"]
        assert "private detail" not in row["detail"]
        assert [
            r["edition"] for r in db.execute("SELECT edition FROM dragon_report")
        ] == ["18:00"]

    def retry(source, edition):
        calls.append(edition)
        publish(source, edition)

    run_due(cfg, now + timedelta(minutes=1), retry, refresh)
    assert calls == ["18:00", "18:15", "18:15"]
    with cfg.db() as db:
        assert db.execute("SELECT count(*) n FROM dragon_report").fetchone()["n"] == 2
        assert (
            db.execute("SELECT state FROM dragon_run WHERE market='SH'").fetchone()[
                "state"
            ]
            == "完成"
        )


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
        db.execute("UPDATE collection_settings SET dragon_days=3,pick_days=2")
        assert len(pools.events(db, day)[0]["SH.600001"]) == 3
        legacy = plan.model_dump()
        legacy["rules"]["技术指标"]["pick_days"] = 10
        assert pools.estimate(db, legacy, day)["技术指标"]["stocks"] == 1
        assert pools.estimate(db, legacy, day)["日线"]["stocks"] == 2
        schedules.update_task(db, "prices", collection=plan, enabled=True)
        pools.follow_today(db, now)
        job = db.execute(
            "SELECT payload FROM job WHERE schedule_code='prices'"
        ).fetchone()
        assert job["payload"]["resolved"] == [
            ["日线", "SH", ["SH.600001", "SH.600010"]],
            ["技术指标", "SH", ["SH.600010"]],
        ]


def test_global_windows(cfg):
    path = "global-settings/pools"
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        values = {"dragon_days": 8, "pick_days": 3}
        assert c.get(path).status_code == 401
        assert c.put(path, json=values).status_code == 401
        assert c.post("login", json={"password": "test-password"}).is_success
        assert c.get(path).json() == {"dragon_days": 5, "pick_days": 5}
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
        schedules.update_task(
            db,
            "prices",
            collection=Selection(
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
            c.post(path + "?fill=分钟&owner=prices", json=snapshot).status_code == 409
        )
        assert (
            c.post(path + "?fill=日线&owner=universe", json=snapshot).status_code == 409
        )
        assert c.post(path + "?fill=日线&owner=prices", json={}).status_code == 409
        result = c.post(path + "?fill=日线&owner=prices", json=snapshot)
        assert result.status_code == 202, result.text
        with cfg.db() as db:
            payload = db.execute(
                "SELECT payload FROM job WHERE id=%s", (result.json()["ids"][0],)
            ).fetchone()["payload"]
            assert payload["plan_code"] == "close"
            assert payload["operation"] == "history"
            assert payload["selection"]["datasets"] == ["日线"]
            assert payload["resolved"] == [["日线", "SH", ["SH.600001", "SH.600010"]]]


def test_evaluation_reuses_completed_result(cfg, monkeypatch):
    """手动和定时评估按市场、日期、版本及排除组去重，样本不足仍可重查。"""
    from guanlan.dragon import experiments
    from guanlan.dragon.plans import evaluate
    from test_closing import NOW, prepare

    calls = []

    def run(source, omit):
        calls.append(omit)
        return {
            "version": experiments.VERSION,
            "omit": omit,
            "comparison": [] if omit == "B" else [1],
            "reason": "样本不足" if omit == "B" else None,
        }

    monkeypatch.setattr(experiments, "run", run)
    with cfg.db() as db:
        prepare(db, "auto", ["日线"])
        for omit in ("A", "A", "B", "B"):
            evaluate(db, "SH", NOW, {"omit": omit})
        assert calls == ["A", "B", "B"]
        assert db.execute("SELECT count(*) AS n FROM dragon_experiment").fetchone()["n"] == 2

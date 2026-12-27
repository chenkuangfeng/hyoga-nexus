"""隔离测试日线可见范围、监控和批量补缺。"""

from fact_seed import revise
from fastapi.testclient import TestClient
from guanlan import jobs, schedules
from guanlan.api import create_app
from guanlan.collection.catalog import Selection
from test_universe import DAY, seed_market


def test_data_center(cfg, monkeypatch):
    with cfg.db() as db:
        seed_market(db)
        db.execute("""INSERT INTO watchlist_item(symbol,market,alias) VALUES ('SH.600006','SH','仅自选');
            INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
            VALUES ('SH','2026-01-07','2026-01-07','csv','b',1,true)""")
        for code in ("universe", "prices"):
            schedules.update_task(
                db,
                code,
                collection=Selection(
                    source="tencent",
                    datasets=["日线"],
                    years=5,
                    exchanges=["SH"] if code == "universe" else [],
                ),
            )
    calls = []

    def collect(cfg, task, client, symbol, *args):
        calls.append((symbol, task["payload"]["repair"]["day"]))

    monkeypatch.setattr("guanlan.sync.collect", collect)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        report = c.get("monitor").json()
        assert next(row for row in report if row["dataset"] == "日线")["last_sync"]
        assert (
            next(row for row in report if row["dataset"] == "日线")["latest"]
            == "2026-01-08"
        )
        assert c.get("daily-data").json()["total"] == 2
        assert c.get("daily-data?universe=false&symbol=SH.600006").status_code == 409
        assert len(c.get("daily-data?symbol=SH.600004").json()["bars"]) == 7
        (row,) = c.get("daily-data?keyword=缺").json()["rows"]
        assert row["expected"] == 2 and len(row["missing"]) == 2
        c.headers["Idempotency-Key"] = "batch"
        path = "daily-data/repair/run"
        items = [{"symbol": row["symbol"], "day": d} for d in row["missing"]]
        assert (
            c.post(
                path,
                json={"items": [*items, {"symbol": "SH.600004", "day": "2026-01-08"}]},
            ).status_code
            == 409
        )
        job = c.post(path, json={"items": items})
        assert job.status_code == 202, job.text
        assert c.post(path, json={"items": items}).json() == job.json()
        with cfg.db() as db:
            db.execute(
                "UPDATE trade_calendar SET is_open=false WHERE business_date='2026-01-07'"
            )
        assert jobs.run_one(cfg)
        assert calls == [("SH.600005", "2026-01-08")]
        c.headers["Idempotency-Key"] = "second"
        assert c.post(path, json={"items": items[:1]}).status_code == 202
        assert jobs.run_one(cfg)
        assert calls == [("SH.600005", "2026-01-08")] * 2


def test_batch_rechecks_watchlist(cfg, monkeypatch):
    """多股请求按目标执行，清单移除后旧任务不能继续采集该股。"""
    from guanlan.collection import engine

    with cfg.db() as db:
        seed_market(db)
        revise(db, "DELETE FROM daily_bar WHERE day='2026-01-08'")
        db.execute("""
             INSERT INTO watchlist_item(symbol,market,alias)
             VALUES ('SH.600004','SH','甲'),('SH.600005','SH','乙')""")
        schedules.update_task(
            db,
            "prices",
            collection=Selection(source="tencent", datasets=["日线"], years=5),
        )
        assert engine.enqueue(
            db,
            "prices",
            "multi",
            "manual",
            repairs=[("SH.600004", DAY), ("SH.600005", DAY)],
        )
        db.execute("DELETE FROM watchlist_item WHERE symbol='SH.600005'")
    calls = []

    def collect(cfg, task, client, symbol, *args):
        calls.append(symbol)

    monkeypatch.setattr("guanlan.sync.collect", collect)
    assert jobs.run_one(cfg)
    assert calls == ["SH.600004"]


def test_quality_drilldown(cfg):
    """无日历不推测缺口，字段为空与整条缺失分开。检查缓存不触发外部采集。"""
    from alembic import command
    from alembic.config import Config
    from guanlan.collection import quality

    config = Config("alembic.ini")
    command.downgrade(config, "024")
    command.upgrade(config, "head")
    with cfg.db() as db:
        seed_market(db)
        schedules.update_task(
            db,
            "universe",
            collection=Selection(
                source="auto",
                datasets=["日线", "估值", "股本", "复权因子", "资金分档", "指标"],
                years=5,
                exchanges=["SH"],
            ),
        )
        db.execute(
            "INSERT INTO watchlist_item(symbol,market) VALUES ('SH.600004','SH')"
        )
        schedules.update_task(
            db,
            "prices",
            collection=Selection(source="auto", datasets=["日线", "技术指标"], years=5),
        )
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.get("monitor/quality").status_code == 401
        assert c.post("login", json={"password": "test-password"}).is_success
        assert c.post("monitor/check").status_code == 202
        data = c.get("monitor/quality").json()
        assert data["fields"]["日线"][:2] == [1, 2]
        assert data["timely"] == [1, 2]
        hit = c.get("daily-data?issue=日线&hit=2026-01-08").json()
        assert hit["total"] == 1 and hit["rows"][0]["missing"] == ["2026-01-08"]
        assert c.get("daily-data?issue=最新日线未到").json()["total"] == 1
        assert c.get("daily-data?sector=无此行业").json()["total"] == 0
        assert c.get("daily-data?issue=日线&hit=2000-01-01").status_code == 422
        assert data["fields"]["成交额"][:2] == [0, 2]
        assert data["fields"]["MA20"] == [0, 0, 0, 1]
        assert data["fields"]["PE"][:2] == [0, 2]
        assert data["unknown"] > 0 and len(data["history"]) == 1
        assert c.get("monitor/quality?watch=true").json()["total"] == 1
        assert c.get("daily-data?issue=日线").json()["rows"][0]["symbol"] == "SH.600005"
        assert c.get("daily-data?market=SZ").json()["total"] == 0
        assert c.get("daily-data?watch=true&symbol=SH.600005").status_code == 409
        detail = c.get(
            "daily-data?symbol=SH.600004&lower=2026-01-08&upper=2026-01-08"
        ).json()
        assert detail["quality"]["matrix"][0]["fields"]["MA20"] == "预热中"
        assert detail["quality"]["unknown"] == 0
        assert c.get("daily-data?lower=2026-01-10&upper=2026-01-09").status_code == 422
    quality.scan(cfg)
    with cfg.db() as db:
        assert db.execute("SELECT count(*) n FROM job").fetchone()["n"] == 1
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        path = "monitor/repair/run"
        assert (
            c.post(
                path, json={"symbol": "SH.600005", "dataset": "技术指标"}
            ).status_code
            == 409
        )
        res = c.post(path, json={"symbol": "SH.600004", "dataset": "技术指标"})
        assert res.status_code == 202, res.text
        with cfg.db() as db:
            task = db.execute(
                "SELECT payload FROM job WHERE id=%s", (res.json()["job_id"],)
            ).fetchone()
            assert task["payload"]["selection"]["datasets"] == ["技术指标"]
        assert jobs.run_one(cfg)
        assert c.get("jobs/" + str(res.json()["job_id"])).json()["state"] == "succeeded"

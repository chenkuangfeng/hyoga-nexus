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
        db.execute("""INSERT INTO watchlist_item(symbol,market,name) VALUES ('SH.600005','SH','缺数');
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
        assert c.get("daily-data?universe=true").json()["total"] == 2
        assert c.get("daily-data?symbol=SH.600004").status_code == 409
        assert (
            len(c.get("daily-data?universe=true&symbol=SH.600004").json()["bars"]) == 7
        )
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
        assert (
            c.post(path, json={"universe": True, "items": items[:1]}).status_code == 202
        )
        assert jobs.run_one(cfg)
        assert calls == [("SH.600005", "2026-01-08")] * 2


def test_batch_rechecks_watchlist(cfg, monkeypatch):
    """多股请求按目标执行，清单移除后旧任务不能继续采集该股。"""
    from guanlan.collection import engine

    with cfg.db() as db:
        seed_market(db)
        revise(db, "DELETE FROM daily_bar WHERE day='2026-01-08'")
        db.execute("""
             INSERT INTO watchlist_item(symbol,market,name)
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

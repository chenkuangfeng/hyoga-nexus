"""隔离数据库校验全市场范围、行情复用和显式回填。"""

from datetime import date, datetime

from fastapi.testclient import TestClient
from guanlan import jobs, purge, watchlist
from guanlan.api import create_app
from guanlan.collection import engine, universe
from guanlan.market.windows import ZONE

DAY = date(2026, 1, 8)


def seed_market(db):
    db.execute("""INSERT INTO job(kind,request_key,payload,state)
        VALUES ('collection','fixture','{}','succeeded');
        INSERT INTO security_master(market,symbol,business_date,provider,identity_key,job_id,name,list_date)
        VALUES ('SH','SH.600004','2026-01-05','csv','a',1,'样本','2026-01-02'),
               ('SH','SH.600005','2026-01-05','csv','b',1,'缺数','2026-01-02'),
               ('SH','SH.900001','2026-01-05','csv','c',1,'非A股','2026-01-02');
        INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
        VALUES ('SH','2026-01-08','2026-01-08','csv','a',1,true);
        INSERT INTO daily_bar(symbol,day,fetched_at,provider,currency,adjust,opening,high,low,closing,job_id)
        SELECT 'SH.600004',d,now(),'csv','CNY','none',10,32,5,12,1
        FROM generate_series('2026-01-02'::date,'2026-01-08'::date,interval '1 day') d""")


def test_universe(cfg, monkeypatch):
    with cfg.db() as db:
        seed_market(db)
        assert not universe.missing(db, "SH.600004", DAY, 5, True)
        assert universe.status(db, ["SH"], DAY)[0]["received"] == 1
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        assert c.get("market-coverage").is_success
        plan = {
            "source": "tencent",
            "datasets": ["日线"],
            "exchanges": ["SH"],
            "years": 5,
        }
        assert c.patch("schedules/prices", json={"collection": plan}).status_code == 422
        assert c.patch("schedules/universe", json={"collection": plan}).is_success
        response = c.post(
            "schedules/universe/run?initialize=true",
            headers={"Idempotency-Key": "init"},
        )
        assert response.status_code == 202, response.text
        with cfg.db() as db:
            assert db.execute("SELECT payload FROM job WHERE id=2").fetchone()[
                "payload"
            ]["market_symbols"] == ["SH.600004", "SH.600005"]
        assert c.post("schedules/universe/stop").is_success
        spec = {"blocks": [{"rules": [{"field": "ma5", "op": "gt", "value": 10}]}]}
        assert not c.post("screening/run", json=spec).json()["rows"]
        rows = c.post("screening/run", json={**spec, "universe": True}).json()["rows"]
        assert {r["symbol"]: r["status"] for r in rows} == {
            "SH.600004": "hit",
            "SH.600005": "missing",
        }
        with cfg.db() as db:
            db.execute("INSERT INTO watchlist_group(name) VALUES ('入选')")
        assert c.post(
            "screening/members",
            json={"universe": True, "symbols": ["SH.600004"], "group_id": 1},
        ).is_success
    with cfg.db() as db:
        watchlist.remove_item(db, "SH.600004")
        archive = db.execute("SELECT archived_at FROM watchlist_archive").fetchone()
        assert purge.purge_archive(db, "SH.600004", archive["archived_at"])
        assert db.execute("SELECT count(*) n FROM daily_bar").fetchone()["n"] == 7
        assert not engine.enqueue(
            db,
            "universe",
            "unknown",
            "scheduled",
            now=datetime(2026, 1, 9, 19, tzinfo=ZONE),
        )
        assert engine.enqueue(
            db,
            "universe",
            "open",
            "scheduled",
            now=datetime(2026, 1, 8, 19, tzinfo=ZONE),
        )
    calls = []

    def fake_collect(cfg, task, client, symbol, *args):
        calls.append((symbol, task["daily_ranges"]))

    monkeypatch.setattr("guanlan.sync.collect", fake_collect)
    assert jobs.run_one(cfg)
    assert calls == [("SH.600005", [(DAY, DAY)])]


def test_overlap_and_browse(cfg):
    """共享日线的两种浏览范围独立，并发 Worker 不能同时派发重复行情请求。"""
    from guanlan import schedules
    from guanlan.collection import coverage, query
    from guanlan.collection.catalog import Selection

    with cfg.db() as db:
        seed_market(db)
        db.execute(
            "INSERT INTO watchlist_item(symbol,market,name) VALUES ('SH.600005','SH','缺数')"
        )
        for code in ("universe", "prices"):
            plan = Selection(
                source="tencent",
                datasets=["日线"],
                years=5,
                exchanges=["SH"] if code == "universe" else [],
            )
            schedules.update_task(db, code, collection=plan)
        assert query.records(db, "日线", "", None, None, 1)["total"] == 0
        assert query.records(db, "日线", "", None, None, 1, universe=True)["total"] == 7
        assert (
            coverage.report(db, "日线", "", None, None, 1, universe=True)["total"] == 2
        )
        wide = jobs.run_schedule_now(db, "universe", "one", initialize=True)
        prices = jobs.run_schedule_now(db, "prices", "two")
        task = jobs.claim(db)
        assert task["id"] == wide
        assert not jobs.claim(db)
        assert jobs.publish(db, task, 100, [])
        assert jobs.claim(db)["id"] == prices

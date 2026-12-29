"""智能选股隔离库回归。运行日和样本均与真实市场无关。"""

from datetime import datetime, timedelta

from fact_seed import bars
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.market.windows import ZONE, cutoff
from guanlan.selection.api import execute
from guanlan.selection.engine import Rules, evaluate, rank
from guanlan.selection.store import settle


def test_rules():
    rows = [
        {
            "closing": 10.0,
            "high": 10.0,
            "opening": 10.0,
            "volume": 100.0,
            "amount": 2e8,
            "turnover": 0.04,
            "previous_close": 10.0,
        }
        for _ in range(21)
    ]
    rows[-1].update(closing=10.5, volume=250.0)
    assert "放量突破" in evaluate(rows, Rules())[1]["scores"]
    rows[0].update(closing=9.0)
    rows[1].update(previous_close=9.0)
    rows[-1].update(closing=9.99, volume=50.0)
    assert "缩量回调" in evaluate(rows, Rules())[1]["scores"]
    rows[-1].update(previous_close=None)
    assert evaluate(rows, Rules())[0] == "缺可比价格"
    hits = [
        {
            "symbol": str(i),
            "sector": "同业",
            "amount": 1,
            "risk": "",
            "scores": {"a": 1, "放量突破": 100 - i, "缩量回调": i},
        }
        for i in range(120)
    ]
    pool = rank(hits, Rules())
    assert len(pool) == 100 and sum(not r["excluded"] for r in pool) == 2


def seed(db, day, history=20):
    """三市场32只，两个风险样本，其余在同一未分类行业。"""
    start = day - timedelta(days=history)
    db.execute(
        "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','fixture','{}','succeeded')"
    )
    db.execute(
        """INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
        SELECT m,d,d,'csv',m||d::text,1,true FROM unnest(ARRAY['SH','SZ','BJ']) m,
        generate_series(%s::date,%s::date,interval '1 day') d""",
        (start, day + timedelta(days=20)),
    )
    states = []
    for i in range(32):
        symbol = ["SH.600", "SZ.000", "BJ.920"][i % 3] + f"{i:03}"
        db.execute(
            """INSERT INTO security_master(market,symbol,business_date,provider,identity_key,job_id,name)
             VALUES(%s,%s,%s,'csv',%s,1,'样本')""",
            (symbol[:2], symbol, start, symbol),
        )
        states.append(
            {
                "market": symbol[:2],
                "symbol": symbol,
                "business_date": day,
                "provider": "csv",
                "identity_key": symbol,
                "job_id": 1,
                "suspended": i == 1,
                "risk_tag": "1" if i == 0 else "0",
            }
        )
        bars(
            db,
            symbol,
            start,
            history + 21,
            high=lambda i: 10 if i < 20 else 11,
            closing=lambda i: 10 if i < 20 else 10.5,
            previous_close=lambda i: 10 if i <= 20 else 10.5,
            volume=lambda i: 250 if i == 20 else 100,
            amount=2e8,
            turnover=0.04,
        )
    db.merge("security_status", states)


def test_selection(cfg):
    now = datetime.now(ZONE)
    day = cutoff(now)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        assert c.get("selection").status_code == 401
        assert c.post("selection/run").status_code == 403
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        assert "日历" in c.post("selection/run").json()["error"]
        assert (
            c.put(
                "selection/settings", json={"breakout": False, "pullback": False}
            ).status_code
            == 422
        )
        with cfg.db() as db:
            seed(db, day)
        assert c.put("selection/settings", json={"automatic": True}).is_success
        with cfg.db() as db:
            run = execute(db, now)
            assert "id" in run, run
        assert c.post("selection/run").json() == run
        path = f"selection/{run['id']}"
        rec = c.get(path).json()
        assert rec["report"]["counts"]["命中"] == 30
        assert len([r for r in rec["report"]["pool"] if not r["excluded"]]) == 2
        assert not rec["outcomes"]
        with cfg.db() as db:
            settle(db, day + timedelta(days=20))
        results = c.get(path).json()["outcomes"]
        assert [r["horizon"] for r in results] == [1, 3, 5, 10, 20]
        assert abs(next(iter(results[0]["returns"].values())) - 0.05) < 1e-6
        c.put("selection/settings", json={"volume_ratio": 4})
        other = c.post("selection/run").json()["id"]
        assert not c.get(f"selection/{other}").json()["report"]["pool"]
        assert len(c.get("selection").json()["runs"]) == 2
        assert rec["report"] == c.get(path).json()["report"]

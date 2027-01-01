"""隔离工作台任务、评分和推荐周期验证。"""

from datetime import datetime

from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.market.windows import ZONE, cutoff
from guanlan.scoring.composite.engine import combine, percentiles
from guanlan.selection.engine import Rules
from guanlan.selection.workflows.engine import select
from guanlan.selection.workflows.queue import tick
from test_selection import seed


def test_scores():
    raw = {
        f"SH.{i}": {
            "pe": i,
            "pb": i,
            "roe": i,
            "growth": i,
            "flow": i,
            "volatility": i,
            "drawdown": i,
        }
        for i in range(30)
    }
    ranks = percentiles(raw)["SH.29"]
    assert ranks["pe"] == 0 and ranks["flow"] == 100
    detail = combine({}, ranks, 80)
    assert detail["coverage"] == 100 and "AI" not in detail["scores"]
    assert combine({}, ranks, None)["total"] is None


def test_group():
    pool = [{"symbol": s, "sector": s, "risk": ""} for s in ("a", "b")]
    rows = select(pool, Rules(), {"mode": "joint"}, {"b": {"score": 20}})
    assert [r["horizon"] for r in rows] == [3, 5]


def test_queue(cfg):
    day = cutoff(datetime.now(ZONE))
    with cfg.db() as db:
        seed(db, day)
        db.execute(
            "INSERT INTO watchlist_item(symbol,market) VALUES ('SH.600001','SH')"
        )
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        assert c.get("workbench/pick").is_success
        assert c.get("workbench/summary/recent").json()["plan"] is None
        for section in ("market", "seats", "index", "capital", "holders", "members"):
            assert c.get(
                "overview", params={"section": section, "subject": "银行"}
            ).is_success
        assert (
            c.post("selection/workflows", json={"automatic": True}).status_code == 422
        )
        version = c.post("selection/workflows", json={}).json()["id"]
        path = f"selection/workflows/{version}/runs"
        job = c.post(path).json()["id"]
        assert c.post(path).json()["id"] == job
        assert tick(cfg)
        row = c.get(f"workbench/runs/{job}").json()
        assert row["state"] == "done", row
        assert c.post(f"selection/runs/{job}/publish").status_code == 409
        assert c.get("picks").json() == []
        path = "watchlist/composite/runs"
        assert c.post(path, json={"symbols": ["SH.600005"]}).status_code == 422
        job = c.post(path, json={}).json()["id"]
        assert tick(cfg)
        row = c.get(f"workbench/runs/{job}").json()
        assert row["state"] == "done", row
        assert row["result"]["items"][0]["symbol"] == "SH.600001"
        assert c.get("watchlist/composite").json()[0]["symbol"] == "SH.600001"


def test_joint_factor():
    import pandas as pd
    from guanlan.quant.event_panel import evaluate

    rows = pd.DataFrame(
        [
            {"day": day, "symbol": str(i), "event": i, "common": i, "target": i / 100}
            for day in range(5)
            for i in range(6)
        ]
    )
    rows.loc[0, "event"] = None
    assert evaluate(rows.drop(columns="common"), None, "dragon.A01")["single"] is None
    result = evaluate(rows, "ROC20", "dragon.A01")
    assert result["days"] == 5 and result["rank_ic"] == 1
    assert result["coverage"] == 29 / 30


def test_auto_and_release(cfg, monkeypatch):
    """定时和手工共用发布窗口。回放不替换已冻结名单。"""
    from datetime import timedelta

    from guanlan.selection.store import settle
    from guanlan.selection.workflows import engine, queue
    from psycopg.types.json import Jsonb

    day = cutoff(datetime.now(ZONE))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.combine(day, datetime.min.time(), ZONE).replace(hour=19)

    monkeypatch.setattr(engine, "datetime", Clock)
    monkeypatch.setattr(queue, "datetime", Clock)
    with cfg.db() as db:
        seed(db, day)
        monkeypatch.setattr(engine, "verify_rules", lambda db, day, rules: True)
        for m in ("SH", "SZ", "BJ"):
            db.execute(
                "INSERT INTO dragon_report(market,day,edition,payload) VALUES(%s,%s,'18:00',%s)",
                (
                    m,
                    day,
                    Jsonb(
                        {
                            "warnings": [],
                            "selected": [{"symbol": "SH.600003", "score": 91}]
                            if m == "SH"
                            else [],
                        }
                    ),
                ),
            )
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        c.post("login", json={"password": "test-password"})
        body = {"verify": True, "automatic": True, "mode": "joint", "publish": True}
        assert c.post("selection/workflows", json=body).is_success
        with cfg.db() as db:
            queue.schedule(db, Clock.now())
            queue.schedule(db, Clock.now())
        assert tick(cfg)
        assert not tick(cfg)
        rows = c.get("picks").json()
        assert len(rows) == 1, c.get("workbench/pick").json()
        assert [x["horizon"] for x in rows[0]["items"] if not x["excluded"]] == [3, 5]
        with cfg.db() as db:
            settle(db, day + timedelta(days=3))
        row = c.get("picks").json()[0]
        assert row["short_returns"] and row["normal_returns"] is None
        with cfg.db() as db:
            settle(db, day + timedelta(days=5))
        assert c.get("picks").json()[0]["normal_returns"]


def test_seats(cfg):
    from test_dragon import seed as seed_dragon

    day = cutoff(datetime.now(ZONE))
    with cfg.db() as db:
        seed_dragon(db, day)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        c.post("login", json={"password": "test-password"})
        data = c.get("overview?section=seats&window=20").json()
        assert data["latest"] == str(day) and data["seats"]
        assert c.get("overview?section=market").is_success
        assert not any(r["interval"] for r in data["rankings"])
        assert all(row["net"] is not None for row in data["seats"])
        assert {row["side"] for row in data["rankings"]} == {"buy", "sell"}
        assert all(row["rank"] == 1 for row in data["rankings"])
        assert {r["code"] for r in data["rankings"]} == {"A", "B"}
        assert data["stocks"][0]["change"] == 0.1
        # 东财池中的涨停原因不能充当行业。仅授权同日同花顺名单后关联。
        assert data["stocks"][0]["industry"] is None
        with cfg.db() as db:
            from guanlan import schedules
            from guanlan.collection.catalog import Selection
            schedules.update_task(db, "boards", collection=Selection(
                source="ths", datasets=["同花顺行业成员"], years=1, targets={"ths_industry":["银行"]}
            ))
            db.execute("""INSERT INTO public_ths_industry_members
                (market,business_date,provider,identity_key,job_id,stock_code,subject)
                SELECT 'SH',%s,'ths','industry',min(id),'600001','银行' FROM job""",(day,))
        assert c.get("overview?section=seats&window=20").json()["stocks"][0]["industry"] == "银行"
        assert data["profiles"][0]["score"] == 73
        assert data["profiles"][0]["direction"] == "偏净买"
        assert data["profiles"][0]["styles"] == ["重复参与", "首板为主"]
        profile=c.get("overview?section=profiles&window=20").json()["profiles"][0]
        assert [x["samples"] for x in profile["performance"]]==[19,17,15,10]
        assert profile["performance"][2]["positive"]==0
        earlier = data["start"]
        past = c.get(f"overview?section=seats&window=5&day={earlier}").json()
        assert past["profiles"][0]["count"] == 5
        assert past["profiles"][0]["day"] == earlier
        assert past["profiles"][0]["score"] == 58
        short=c.get(f"overview?section=profiles&window=5&day={earlier}").json()["profiles"][0]
        assert short["performance"][2]["positive"] is None


def test_profile_partial():
    """未知方向不推断净买，匿名席位不打分。"""
    from guanlan.overview.seats import profiles

    row = {
        "code": "A",
        "day": 1,
        "symbol": "S",
        "name": "甲",
        "label": None,
        "net": None,
    }
    result = profiles([row, dict(row, code=None)], 5)
    assert len(result) == 1
    assert result[0]["known"] == 0
    assert result[0]["direction"] == "方向样本不足"
    assert result[0]["score"] == 14


def test_resume_and_cancel(cfg):
    """恢复已冻结初筛，不因底层排名重新计算而改变候选。"""
    from guanlan.selection.workflows.queue import enqueue
    from psycopg.types.json import Jsonb

    day = cutoff(datetime.now(ZONE))
    spec = {"mode": "normal", "rules": Rules().model_dump(), "factors": {}}
    with cfg.db() as db:
        job = enqueue(db, "pick", day, spec)["id"]
        db.execute(
            "UPDATE work_run SET state='running',result=%s WHERE id=%s",
            (Jsonb({"pool": [], "run": 1, "counts": {}, "total": 30}), job),
        )
    assert tick(cfg)
    with cfg.db() as db:
        assert (
            db.execute("SELECT result FROM work_run WHERE id=%s", (job,)).fetchone()[
                "result"
            ]["total"]
            == 30
        )
        job = enqueue(db, "pick", day, spec)["id"]
        db.execute("UPDATE work_run SET state='cancelled' WHERE id=%s", (job,))
    assert not tick(cfg)


def test_migration_round_trip(cfg):
    """只在测试 schema 回退，既有报告和技术评分配置保留。"""
    from alembic import command
    from alembic.config import Config

    config = Config("alembic.ini")
    with cfg.db() as db:
        db.execute(
            "INSERT INTO selection_run(day,digest,report) VALUES(current_date,'before','{}')"
        )
    command.downgrade(config, "040")
    command.upgrade(config, "head")
    with cfg.db() as db:
        assert (
            db.execute("SELECT digest FROM selection_run").fetchone()["digest"]
            == "before"
        )
        assert db.execute("SELECT version FROM score_rule WHERE active").fetchone()


def test_duplicate_release(cfg):
    """旧版重复确认不恢复已经被替换的榜。"""
    from datetime import timedelta

    from guanlan.selection.store import settle
    from guanlan.selection.workflows.engine import release
    from psycopg.types.json import Jsonb

    day = datetime.now(ZONE).date()
    with cfg.db() as db:
        seed(db, day)
        run = db.execute(
            """INSERT INTO selection_run(day,digest,report) VALUES(%s,'empty',%s)
              RETURNING id""",
            (
                day,
                Jsonb(
                    {"rules": {"include_bj": True}, "pool": [{"symbol": "SH.600003"}]}
                ),
            ),
        ).fetchone()["id"]
        for i in (1, 2):
            db.execute(
                """INSERT INTO work_run(id,kind,day,spec,state) VALUES(%s,'pick',%s,'{}','done')""",
                (i, day),
            )
        for i in (1, 2, 1):
            release(
                db,
                {
                    "day": day,
                    "id": i,
                    "spec": {"verify": True},
                    "result": {"run": run, "verified": True},
                },
            )
        assert db.execute("SELECT id FROM pick_release WHERE active").fetchall() == [
            {"id": 2}
        ]
        settle(db, day + timedelta(days=5))
        assert (
            db.execute("SELECT count(*) n FROM selection_outcome").fetchone()["n"] == 3
        )

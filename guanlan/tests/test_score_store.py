"""评分的独立 PostgreSQL 集成验证。"""

from datetime import date, datetime, timedelta

from fact_seed import bars, revise
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.backtesting import score_samples
from guanlan.market.windows import ZONE
from guanlan.scoring.config import Rules
from guanlan.scoring.store import automatic_scores, calculate

START = date(2025, 1, 1)


def seed(db, n=90, legacy=False):
    db.execute("""INSERT INTO watchlist_item(symbol,market,note) VALUES
       ('SH.600001','SH',''),('SH.600002','SH',''),('SH.600003','SH','');
       INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','bars','{}','succeeded')""")
    if not legacy:
        for symbol in ("SH.600001", "SH.600002", "SH.600003"):
            bars(
                db,
                symbol,
                START,
                min(n, 60) if symbol == "SH.600003" else n,
                high=20,
                closing=lambda i, symbol=symbol: (
                    (1800 - 5 * i if symbol == "SH.600002" else 1000 + 5 * i) / 100
                ),
                volume=lambda i: 100 + i,
            )
        return
    db.execute(
        """INSERT INTO daily_bar(symbol,day,fetched_at,provider,currency,adjust,
           opening,high,low,closing,volume,job_id)
           SELECT symbol,date '2025-01-01'+i,now(),'csv','CNY','none',10,20,5,
              CASE WHEN symbol='SH.600002' THEN 18-i*0.05 ELSE 10+i*0.05 END,100+i,1
           FROM watchlist_item CROSS JOIN generate_series(0,%s) i
           WHERE symbol!='SH.600003' OR i<60""",
        (n - 1,),
    )


def test_api_versions_pool_history(cfg):
    with cfg.db() as db:
        seed(db)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        assert c.get("scores/rules").status_code == 401
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        default = c.get("scores/rules").json()[0]
        assert default["config"] == Rules().model_dump(mode="json")
        assert c.post("scores/run", json={"symbols": ["SZ.000001"]}).status_code == 403
        assert c.post("scores/run", json={"tradeDate": "2099-01-01"}).status_code == 422
        first = c.post("scores/run", json={}).json()
        assert first["days"] == 240
        a, b, missing = first["items"]
        assert a["rank"] == 1 and a["percentile"] == 100 and b["percentile"] == 50
        assert missing["totalScore"] is None and missing["rank"] is None
        assert c.post("scores/run", json={}).json()["days"] == 0
        assert (
            c.post(
                "scores/query", json={"minimum": {"totalScore": a["totalScore"]}}
            ).json()["total"]
            == 1
        )
        assert (
            c.post(
                "scores/query", json={"sortBy": "maScore", "direction": "asc"}
            ).json()["items"][0]["rank"]
            == 2
        )
        assert c.post("scores/query", json={"sortBy": "invalid"}).status_code == 422
        history = c.get("scores/history/SH.600001").json()["items"]
        assert len(history) == 90 and history[0]["scoreDetails"]
        assert (
            history[0]["scoreChange5d"]
            == history[0]["totalScore"] - history[5]["totalScore"]
        )
        assert (
            history[26]["status"] == "insufficient"
            and history[25]["scoreChange1d"] is None
        )
        day = history[10]["tradeDate"]
        selected = c.post(
            "scores/run",
            json={"symbols": ["SH.600001"], "tradeDate": day, "rebuild": True},
        ).json()
        assert selected["items"] == [history[10]]
        assert (
            c.post(
                "scores/rules",
                json={"version": "v2", "config": {"weights": {"ma": 50}}},
            ).status_code
            == 422
        )
        cfg2 = {
            "version": "v2",
            "config": {
                "weights": {
                    "ma": 100,
                    "vol": 0,
                    "kdj": 0,
                    "macd": 0,
                    "boll": 0,
                    "rsi": 0,
                }
            },
            "activate": True,
        }
        assert c.post("scores/rules", json=cfg2).status_code == 201
        assert c.post("scores/rules", json=cfg2).status_code == 409
        assert c.get("scores/history/SH.600001").json()["items"] == []
        result = c.post("scores/run", json={"symbols": ["SH.600001"]}).json()["items"][
            0
        ]
        assert (
            result["totalScore"] == 100
            and result["grade"] == "S"
            and result["ruleVersion"] == "v2"
        )
        assert c.post("scores/rules/v1/activate").is_success
        assert c.get("scores/history/SH.600001").json()["items"] == history
    with cfg.db() as db:
        assert (
            len(
                list(score_samples(db, "v1", START, START + timedelta(days=89), 0, 100))
            )
            == 52
        )


def test_incremental_matches_replay(cfg):
    with cfg.db() as db:
        seed(db)
        assert (
            automatic_scores(db, datetime(2025, 3, 21, 17, tzinfo=ZONE))["days"] == 218
        )
    with cfg.db() as db:
        assert automatic_scores(db, datetime(2025, 3, 21, 18, tzinfo=ZONE))["days"] == 2
        before = db.facts(
            "technical_score",
            "SELECT symbol,day,result FROM technical_score ORDER BY 1,2",
        ).fetchall()
        calculate(db, "v1", Rules(), date(2025, 3, 21), rebuild=True)
        assert (
            before
            == db.facts(
                "technical_score",
                "SELECT symbol,day,result FROM technical_score ORDER BY 1,2",
            ).fetchall()
        )
    with cfg.db() as db:
        revise(
            db,
            "UPDATE daily_bar SET closing=7,fetched_at=now() WHERE day='2025-03-20' AND symbol='SH.600001'",
        )
    with cfg.db() as db:
        assert (
            automatic_scores(db, datetime(2025, 3, 21, 19, tzinfo=ZONE))["days"] == 80
        )


def test_failure_isolation_and_suspension(cfg, monkeypatch):
    from guanlan.scoring import store

    advance = store.step

    def fail_one(state, bar, r, **kwargs):
        if bar["symbol"] == "SH.600002":
            raise ArithmeticError
        return advance(state, bar, r, **kwargs)

    monkeypatch.setattr(store, "step", fail_one)
    with cfg.db() as db:
        seed(db)
        db.merge(
            "security_status",
            [
                {
                    "market": "SH",
                    "symbol": "SH.600001",
                    "business_date": "2025-03-31",
                    "provider": "csv",
                    "identity_key": "s",
                    "job_id": 1,
                    "suspended": True,
                }
            ],
        )
        result = calculate(db, "v1", Rules(), date(2025, 3, 31))
        assert result["errors"] == ["SH.600002"]
        assert result["processed"] == 2
        assert (
            db.facts(
                "technical_score",
                "SELECT result->>'status' AS s FROM technical_score WHERE day='2025-03-31'",
            ).fetchone()["s"]
            == "suspended"
        )


def test_upgrade_existing_and_repeated(cfg):
    """已有日线和自选升级后仍可重放，重复升级不覆盖自定义版本。"""
    from alembic import command
    from alembic.config import Config

    conf = Config("alembic.ini")
    command.downgrade(conf, "016")
    with cfg.db() as db:
        seed(db, 65, legacy=True)
    command.upgrade(conf, "head")
    with cfg.db() as db:
        assert calculate(db, "v1", Rules(), date(2025, 3, 6))["days"] == 190
        db.execute(
            "INSERT INTO score_rule(version,config) SELECT 'test',config FROM score_rule WHERE active"
        )
    command.upgrade(conf, "head")
    with cfg.db() as db:
        assert db.execute("SELECT count(*) n FROM score_rule").fetchone()["n"] == 2
        assert (
            db.facts(
                "technical_score",
                "SELECT count(*) n FROM technical_score WHERE total IS NOT NULL",
            ).fetchone()["n"]
            == 2
        )


def test_trade_gap_and_ties(cfg):
    from guanlan.scoring.query import ranked

    with cfg.db() as db:
        seed(db, 90)
        revise(
            db,
            """UPDATE daily_bar a SET closing=b.closing FROM daily_bar b WHERE
           a.day=b.day AND a.symbol='SH.600002' AND b.symbol='SH.600001'""",
        )
        db.execute("""INSERT INTO trade_calendar(market,business_date,provider,identity_key,job_id,is_open)
          VALUES ('SH','2025-04-01','csv','t',1,true)""")
        calculate(db, "v1", Rules(), date(2025, 4, 1))
        latest = ranked(db, "v1", date(2025, 3, 31), date(2025, 4, 1))
        assert all(
            r["rank"] is None and r["result"]["status"] == "missing" for r in latest[:3]
        )
        assert [(r["rank"], r["percentile"]) for r in latest[3:]] == [
            (1, 100),
            (1, 100),
        ]


def test_status_revision_replays_one_symbol(cfg):
    """历史停牌修订触发单股重放，下一轮不重复处理。"""
    now = datetime(2025, 3, 21, 19, tzinfo=ZONE)
    with cfg.db() as db:
        seed(db)
        automatic_scores(db, now)
    with cfg.db() as db:
        db.merge(
            "security_status",
            [
                {
                    "market": "SH",
                    "symbol": "SH.600001",
                    "business_date": "2025-03-20",
                    "provider": "csv",
                    "identity_key": "s",
                    "job_id": 1,
                    "suspended": True,
                }
            ],
        )
    with cfg.db() as db:
        result = automatic_scores(db, now)
        assert (result["processed"], result["days"]) == (1, 80)
        assert db.facts(
            "technical_score",
            """SELECT total,result->>'status' AS status FROM technical_score
            WHERE symbol='SH.600001' AND day='2025-03-20'""",
        ).fetchone() == {"total": None, "status": "suspended"}
    with cfg.db() as db:
        assert automatic_scores(db, now)["processed"] == 0


def test_shared_technicals(cfg):
    """共享股与自选去重，默认值不受自定义评分参数影响，排名仍只含自选股。"""
    from guanlan.scoring.query import ranked

    now = datetime(2025, 3, 31, 19, tzinfo=ZONE)
    with cfg.db() as db:
        seed(db)
        db.execute("""INSERT INTO shared_security VALUES ('SH.600001'),('SH.600004');
            INSERT INTO shared_dataset SELECT symbol,'日线' FROM shared_security""")
        bars(db, "SH.600004", START, 90, volume=100, closing=lambda i: 10 + i / 10)
    with cfg.db() as db:
        assert automatic_scores(db, now)["processed"] == 4
        row = db.facts(
            "technical_daily",
            "SELECT count(*) n, max(ma5) ma FROM technical_daily WHERE symbol='SH.600004'",
        ).fetchone()
        assert row["n"] == 86 and float(row["ma"]) == 18.7
        assert {r["symbol"] for r in ranked(db, "v1", now.date(), now.date())} == {
            "SH.600001",
            "SH.600002",
        }
    with cfg.db() as db:
        assert automatic_scores(db, now)["processed"] == 0
        custom = Rules(ma=(3, 8, 15, 45), rsi=7)
        calculate(db, "v1", custom, now.date(), ["SH.600001"], rebuild=True)
        row = db.facts(
            "technical_daily",
            "SELECT ma5,rsi14 FROM technical_daily WHERE symbol='SH.600001' ORDER BY trade_date DESC LIMIT 1",
        ).fetchone()
        assert float(row["ma5"]) == 14.35 and row["rsi14"] == 100


def test_technical_upgrade(cfg):
    """旧混合计划保留日线，纯指标计划停用，不隐式增加网络采集。"""
    from alembic import command
    from alembic.config import Config
    from psycopg.types.json import Jsonb

    config = Config("alembic.ini")
    for datasets in (["日线", "技术指标"], ["技术指标"]):
        command.downgrade(config, "026")
        with cfg.db() as db:
            db.execute(
                "UPDATE schedule_task SET enabled=true,schedule_config=%s WHERE code='prices'",
                (Jsonb({"collection": {"source": "auto", "datasets": datasets}}),),
            )
        command.upgrade(config, "head")
        with cfg.db() as db:
            row = db.execute(
                "SELECT enabled,schedule_config FROM schedule_task WHERE code='prices'"
            ).fetchone()
            assert row["enabled"] == ("日线" in datasets)
            if row["enabled"]:
                assert row["schedule_config"]["collection"]["datasets"] == ["日线"]
            else:
                assert "collection" not in row["schedule_config"]


def test_market_scores_continue_after_batch(cfg):
    """超过单轮上限后只处理剩余证券，快照登记不扩大行情计算范围。"""
    now = datetime(2025, 1, 6, 19, tzinfo=ZONE)
    with cfg.db() as db:
        db.execute("""INSERT INTO job(kind,request_key,payload,state)
            VALUES ('collection','market','{}','succeeded');
            INSERT INTO shared_security SELECT 'SH.'||i FROM generate_series(600001,600027) i;
            INSERT INTO shared_dataset SELECT symbol,'日线' FROM shared_security
                WHERE symbol!='SH.600027'""")
        for i in range(600001, 600028):
            bars(db, f"SH.{i}", START, 6, volume=100)
    for expected in (25, 1, 0):
        with cfg.db() as db:
            assert automatic_scores(db, now)["processed"] == expected
    with cfg.db() as db:
        assert db.facts(
            "technical_daily", "SELECT count(DISTINCT symbol) n FROM technical_daily"
        ).fetchone()["n"] == 26
        assert not db.execute(
            "SELECT FROM score_progress WHERE symbol='SH.600027'"
        ).fetchone()

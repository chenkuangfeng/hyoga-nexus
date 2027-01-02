"""采集、质量检查和量化输入必须使用同一证券日与披露口径。"""

from datetime import timedelta

from fact_seed import revise
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.collection import catalog, quality, source_audit
from guanlan.market.inputs import financial_updates
from psycopg.types.json import Jsonb
from test_universe import DAY, seed_market


def test_routes(cfg):
    """目录取全集，主源失败、备用源成功、空返回、未执行分别统计。"""
    routes = set(source_audit.routes())
    assert {d for _, d, _ in routes} == set(catalog.OWNER)
    assert {p for p, _, _ in routes} == set(catalog.FEEDS) | {"csv", "local"}
    with cfg.db() as db:
        db.execute(
            """INSERT INTO job(kind,request_key,payload,state,finished_at,result)
          VALUES ('collection','audit','{}','succeeded',now(),%s)""",
            (
                Jsonb(
                    [
                        {
                            "dataset": "日线",
                            "market": "SH",
                            "attempts": [
                                {"provider": "eastmoney", "error": "incomplete"},
                                {"provider": "tencent", "received": 1},
                            ],
                        },
                        {
                            "dataset": "日线",
                            "market": "SZ",
                            "attempts": [{"provider": "eastmoney"}],
                            "received": 0,
                        },
                    ]
                ),
            ),
        )
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.get("monitor/sources").status_code == 401
        assert c.post("login", json={"password": "test-password"}).is_success
        rows = {
            (r["provider"], r["dataset"], r["market"]): r
            for r in c.get("monitor/sources").json()
        }
    assert set(rows) == routes
    assert rows["eastmoney", "日线", "SH"]["failed"] == 1
    assert rows["tencent", "日线", "SH"]["received"] == 1
    assert rows["eastmoney", "日线", "SZ"]["empty"] == 1
    assert rows["tushare_pro", "日线", "SH"]["configuration"] == "缺凭据"
    assert rows["csv", "日线", "SH"]["attempts"] == 0
    assert rows["csv", "日线", "SH"]["check"] == "未检查"
    with cfg.db() as db:
        seed_market_for_audit = db.execute("SELECT id FROM job").fetchone()["id"]
        db.execute(
            """INSERT INTO financial_indicator(market,symbol,business_date,provider,identity_key,job_id,roe)
            VALUES ('SH','SH.600004','2026-01-08','csv','bad',%s,0)""",
            (seed_market_for_audit,),
        )
    quality.scan(cfg)
    with cfg.db() as db:
        data = source_audit.report(db)
    assert not [r["dataset"] for r in data if r["check"] == "检查失败"]
    assert (
        next(
            r
            for r in data
            if r["dataset"] == "指标" and r["provider"] == "csv" and r["market"] == "SH"
        )["invalid"]
        == 1
    )
    assert next(r for r in data if r["dataset"] == "日线")["check"] == "无记录"


def test_input_quality(cfg):
    code = "SH.600004"
    with cfg.db() as db:
        seed_market(db)
        revise(
            db,
            "UPDATE daily_bar SET reference_price='-1',previous_close='10',volume='100',amount='1200'",
        )
        db.execute("""INSERT INTO capital_flow(market,symbol,business_date,provider,identity_key,job_id,bucket,net,net_ratio)
          VALUES ('SH','SH.600004','2026-01-08','csv','a',1,'小单',0,0)""")
        db.execute("""INSERT INTO financial_indicator(market,symbol,business_date,provider,identity_key,job_id,report_period,extra,roe)
          VALUES ('SH','SH.600004','2025-12-31','csv','a',1,'2025-12-31','{"filing_date":"2026-01-08"}',0)""")
        scope = {
            "lo": DAY,
            "hi": DAY,
            "limits": {k: {code: DAY} for k in (*quality.FIELDS, *quality.POINTS)},
        }

        def inspect():
            return quality.inspect(db, scope, [code], True)[code]["matrix"][0]["fields"]

        data = inspect()
        assert data["主力净额"] == data["资金五档"] == data["主力占比"] == "缺失"
        assert data["可见财报"] == data["交易状态"] == "缺失"
        assert data["可比价依据"] == data["VWAP输入"] == data["价格关系"] == "齐全"
        db.execute("""UPDATE financial_indicator SET extra='{"filing_date":"2026-01-07"}';
        INSERT INTO capital_flow(market,symbol,business_date,provider,identity_key,job_id,bucket,net,net_ratio)
        SELECT 'SH','SH.600004','2026-01-08','csv',b,1,b,0,0 FROM unnest(ARRAY['主力','超大单','大单','中单']) b""")
        data = inspect()
        assert data["主力净额"] == data["资金五档"] == data["主力占比"] == "齐全"
        assert data["可见财报"] == data["ROE"] == "齐全" and data["ROA"] == "缺失"
        assert data["主力分档一致性"] == "齐全"
        db.execute("UPDATE capital_flow SET net=100 WHERE bucket='超大单'")
        assert inspect()["主力分档一致性"] == "不一致"


def test_delayed_revision():
    newer = {"symbol": "x", "report_period": DAY, "extra": {"filing_date": str(DAY)}}
    older = {
        **newer,
        "report_period": DAY - timedelta(days=90),
        "extra": {"filing_date": str(DAY + timedelta(days=1))},
    }
    assert list(financial_updates([older, newer])) == [(DAY, newer)]


def test_historical_members(cfg):
    """历史指数、概念成分仅从观测日起生效，保留六位代码和补零的短代码。"""
    import pandas as pd
    from guanlan.quant.supplement import members

    with cfg.db() as db:
        for concept, table in [
            (False, "public_index_stock_cons_weight_csindex"),
            (True, "public_ths_concept_members"),
        ]:
            db.execute(f"""CREATE TEMP TABLE {table} (subject text,business_date date,record_id text,provider text);
            INSERT INTO {table} VALUES ('成分','2026-01-08','600004','ths'),('成分','2026-01-08','1','ths'),
            ('成分','2026-01-08','6000049','ths'),('成分','2026-01-09','600005','ths')""")
            pool = pd.DataFrame(
                True,
                index=[DAY - timedelta(days=1), DAY, DAY + timedelta(days=1)],
                columns=["SH.600004", "SZ.000001", "SH.600005"],
            )
            members(db, pool, ["成分"], concept)
            assert pool.values.tolist() == [
                [False] * 3,
                [True, True, False],
                [False, False, True],
            ]


def test_industry_members():
    """训练和策略共用布尔掩码，不把此前已剔除的股票加回。"""
    import pandas as pd
    from guanlan.quant.ranking import restrict_industries

    pool = pd.DataFrame(
        [[True, False], [True, True]], columns=["SH.600001", "SH.600002"]
    )
    restrict_industries(
        pool, {0: {"600001": "银行", "600002": "银行"}, 1: {"600002": "银行"}}, ["银行"]
    )
    assert pool.values.tolist() == [[True, False], [False, True]]


def test_quality_publication(cfg, monkeypatch):
    """增量保留未变股票，取消和失败都不消费下次需要的标记。"""
    from guanlan import schedules
    from guanlan.collection import source_snapshot

    with cfg.db() as db:
        seed_market(db)
        schedules.update_task(
            db,
            "universe",
            collection=catalog.Selection(
                source="auto", datasets=["日线", "指标"], years=5, exchanges=["SH"]
            ),
        )
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as client:
        client.headers["X-Guanlan"] = "1"
        assert client.get("monitor/runs").status_code == 401
        assert client.post("login", json={"password": "test-password"}).is_success

        def run(mode):
            assert client.post("monitor/check?incremental=" + mode).status_code == 202
            return client.get("monitor/runs").json()[0]

        first = run("false")
        assert first["state"] == "done"
        assert (
            client.get(f"monitor/runs/{first['id']}/issues?field=日线").json()["total"]
            == 1
        )
        assert run("true")["report"]["reused"] == 2
        with cfg.db() as db:
            db.execute("""INSERT INTO financial_indicator(market,symbol,business_date,provider,identity_key,job_id,report_period,extra,roe)
            VALUES ('SH','SH.600004','2025-12-31','csv','a',1,'2025-12-31','{"filing_date":"2026-01-07"}',0)""")
        previous = client.get("monitor/quality").json()["fields"]

        def interrupt(db, progress):
            rid = client.get("monitor/runs").json()[0]["id"]
            assert client.post(f"monitor/runs/{rid}/cancel").is_success
            progress()

        def fail(db, progress):
            raise RuntimeError("injected")

        with monkeypatch.context() as patch:
            patch.setattr(source_snapshot, "scan", interrupt)
            assert run("true")["state"] == "cancelled"
            patch.setattr(source_snapshot, "scan", fail)
            assert run("true")["state"] == "failed"
        assert client.get("monitor/quality").json()["fields"] == previous
        changed = run("true")
        assert changed["processed"] == changed["report"]["reused"] == 1
        data = client.get("monitor/quality").json()["fields"]
        assert data != previous
        full = run("false")
        assert full["report"]["added"] == full["report"]["resolved"] == 0
        assert client.get("monitor/quality").json()["fields"] == data


def test_revision_visibility_and_receipt(cfg):
    from guanlan.collection.receipts import record
    from guanlan.market.inputs import financial_rows

    with cfg.db() as db:
        seed_market(db)
        db.execute("""INSERT INTO financial_indicator(market,symbol,business_date,provider,identity_key,job_id,report_period,extra,roe)
            VALUES ('SH','SH.600004','2025-12-31','csv','a',1,'2025-12-31','{"filing_date":"2026-01-07"}',1);
            UPDATE financial_indicator SET roe=2;
            UPDATE financial_indicator SET roe=2;
            UPDATE input_version SET observed_at='2026-02-01 00:00Z' WHERE relation='financial_indicator'""")
        history = list(financial_updates(financial_rows(db, ["SH.600004"], DAY)))
        assert [(str(d), r["roe"]) for d, r in history] == [
            ("2026-01-07", 1),
            ("2026-02-01", 2),
        ]
        for code in ["SH.600004", "SH.600004", "SH.600005"]:
            record(
                db,
                1,
                "指标",
                "SH",
                "csv",
                [{"s": code, "d": DAY, "b": {"roe": 1, "secret": "hidden"}}],
            )
        rows = db.execute(
            "SELECT fields FROM input_receipt WHERE dataset='指标'"
        ).fetchall()
        assert len(rows) == 2 and all(r["fields"] == ["roe"] for r in rows)

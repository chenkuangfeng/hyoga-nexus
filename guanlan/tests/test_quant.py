"""使用合成行情验证开源算子和本地量化队列。"""

from datetime import datetime

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.market.windows import ZONE, cutoff
from guanlan.quant.factors import ALPHA101, QLIB, compute, registry
from guanlan.quant.queue import tick
from test_selection import seed


def test_library():
    for item in registry().values():
        assert any("一" <= char <= "龥" for char in item["description"])
    assert len(QLIB) == 158 and len(ALPHA101) == 82
    x = pd.DataFrame(np.random.default_rng(12).uniform(10, 11, (280, 31)))
    f = {
        k: x + n
        for k, n in zip(
            ["close", "open", "high", "low", "vwap", "volume"],
            [0, -0.1, 0.2, -0.2, 0, 150],
            strict=True,
        )
    }
    for key in registry():
        if key.startswith("dragon."):
            continue
        fields = (
            {k: v.iloc[:, :1] for k, v in f.items()} if key.startswith("TA.") else f
        )
        assert compute(key, fields).shape == fields["close"].shape
    assert np.allclose(compute("ROC5", f).iloc[20], x.iloc[15] / x.iloc[20])
    assert np.allclose(compute("alpha101", f).iloc[20], 0.1 / 0.401)


def test_quant(cfg):
    day = cutoff(datetime.now(ZONE))
    with cfg.db() as db:
        seed(db, day, 100)
        db.merge(
            "security_status",
            [
                {
                    "market": s[:2],
                    "symbol": s,
                    "business_date": d,
                    "provider": "csv",
                    "identity_key": s + str(d),
                    "job_id": 1,
                    "suspended": False,
                    "risk_tag": "0",
                    "limit_up": 15,
                    "limit_down": 6,
                }
                for s in [r["symbol"] for r in db.execute("SELECT symbol FROM a_share")]
                for d in [
                    r["business_date"]
                    for r in db.execute(
                        "SELECT business_date FROM trade_calendar WHERE market='SH' AND business_date<%s",
                        (day,),
                    )
                ]
            ],
        )
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        assert c.get("quant").status_code == 401
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        custom = {"code": "MY1", "description": "实体", "formula": "(close-open)/open"}
        preview = c.post("quant/features", json=custom).json()
        assert len(preview["sample"]) == 3
        assert c.post("quant/features?save=true", json=custom).is_success
        assert c.post("quant/features?save=true", json=custom).status_code == 409
        assert preview["key"] in c.get("quant").json()["factors"]
        job = c.post(
            "quant/runs",
            json={
                "kind": "diagnostic",
                "days": 50,
                "rules": {"include_bj": True, "amount": 0},
                "learning": {"train_pct": 80, "features": [preview["key"], "ROC5"]},
            },
        ).json()
        assert tick(cfg)
        report = c.get("quant/runs/" + str(job["id"])).json()
        assert report["state"] == "done", report["error"]
        assert len(report["result"]["rows"]) == 2
        dataset = {
            "name": "测试样本",
            "days": 180,
            "rules": {},
            "learning": {"features": ["ROC5"]},
        }
        ids = [c.post("quant/datasets", json=dataset).json()["id"] for _ in range(2)]
        assert ids[0] != ids[1]
        fields = {f["token"]: f for f in c.get("quant/feature-fields").json()}
        assert fields["ps"]["table"] == "valuation_daily"
        assert fields["roa"]["key"] == "FIN.roa"
        assert fields["main_net_ratio"]["key"] == "FLOW.net_ratio"
        path = f"quant/datasets/{ids[0]}"
        assert c.get(path + "/coverage").json()["latest"] is None
        assert [row["id"] for row in c.get("quant").json()["datasets"]][:2] == ids[::-1]
        dataset["learning"]["features"] = ["dragon.A01"]
        assert c.post("quant/datasets", json=dataset).status_code == 422
        dataset.update(
            days=85,
            rules={"include_bj": True, "amount": 0},
            learning={"features": ["X.margin=roa/ps", "ROC5"]},
        )
        version = c.post("quant/datasets", json=dataset).json()["id"]
        path = f"quant/datasets/{version}"
        assert c.post(path + "/preview").is_success
        assert tick(cfg)
        coverage = c.get(path + "/coverage").json()
        assert {r["key"] for r in coverage["sources"]} == {"FIN.roa", "VAL.ps", "bars"}
        assert {"指标", "估值", "日历", "交易状态", "证券", "日线"} <= {
            r["dataset"] for r in coverage["plan"]["rows"]
        }
        latest = coverage["latest"]
        assert latest["state"] == "done", latest["error"]
        assert latest["inputs"]["bars"]["valid"] == latest["total"] > 0
        assert latest["inputs"]["FIN.roa"]["valid"] == 0
        assert latest["inputs"]["VAL.ps"]["samples"][-1]["value"] is None
        for kind in ("factor", "optimize", "replay"):
            req = c.post(
                "quant/runs",
                json={"kind": kind, "days": 50, "rules": {"include_bj": True}},
            )
            assert req.status_code == 202
            path = "quant/runs/" + str(req.json()["id"])
            if kind == "replay":
                assert c.post(path + "/cancel").is_success
                assert not tick(cfg)
                continue
            assert tick(cfg)
            rec = c.get(path).json()
            assert rec["state"] == "done", rec
            if kind == "optimize":
                assert len(rec["result"]["trials"]) == 3
        combo = c.post(
            "quant/recipes",
            json={"name": "均线组合", "kind": "因子组合", "features": ["MA5", "ROC5"]},
        )
        assert combo.is_success
        assert c.get("quant").json()["recipes"][0]["body"]["features"] == [
            "MA5",
            "ROC5",
        ]
        saved = c.post(
            "quant/recipes",
            json={
                "name": "收益排序",
                "kind": "多因子",
                "include_bj": True,
                "weights": [{"field": "ROC5", "weight": -1}],
                "holding": 3,
                "topk": 5,
            },
        )
        assert saved.is_success, saved.text
        version = saved.json()["id"]
        assert (
            c.post(
                "quant/recipes",
                json={"name": "非法", "kind": "规则", "entry": {"field": "__import__"}},
            ).status_code
            == 422
        )
        for kind, engine in [
            ("pick", "快速"),
            ("strategy", "快速"),
            ("search", "快速"),
            ("strategy", "精细"),
        ]:
            body = {
                "kind": kind,
                "days": 50,
                "recipe_id": version,
                "execution": {"engine": engine, "capacity": 100},
            }
            if kind == "search":
                body["execution"]["search"] = {"topk": [2, 4]}
            req = c.post("quant/runs", json=body)
            assert req.status_code == 202, req.text
            assert tick(cfg)
            rec = c.get("quant/runs/" + str(req.json()["id"])).json()
            assert rec["state"] == "done", rec
            result = rec["result"]
            if kind == "pick":
                assert len(result["picks"]) == 5
            else:
                m = result["metric"]
                assert m["filled"] > 0
                assert len(result["search"]) == (2 if kind == "search" else 0)
                for d in m["curve"]:
                    total = sum(
                        v["amount"] for v in m["positions"] if v["day"] == d["day"]
                    )
                    assert np.isclose(d["cash"] + total, d["nav"] * 1e6)
        assert c.post(f"quant/recipes/{version}/subscribe?enabled=true").is_success
        from guanlan.quant.recipes import schedule_picks

        with cfg.db() as db:
            schedule_picks(db, day)
            schedule_picks(db, day)
            assert (
                db.execute(
                    "SELECT count(*) n FROM quant_experiment WHERE request ? 'auto_pick'"
                ).fetchone()["n"]
                == 1
            )


def sample_panel(n=240):
    """特征中人为注入可学习的持续收益，验证时间切分与方向。"""
    dates = pd.date_range("2023-01-01", periods=n).date
    cols = [f"SH.6{i:05}" for i in range(32)]
    rng = np.random.default_rng(42)
    r = rng.normal(0.001, 0.002, (n, 32)) + np.linspace(-0.005, 0.005, 32)
    close = pd.DataFrame(10 * np.cumprod(1 + r, axis=0), index=dates, columns=cols)
    f = {
        "open": close.shift().fillna(10),
        "high": close * 1.02,
        "low": close * 0.98,
        "close": close,
        "vwap": close * 0.99,
        "volume": close * 10000,
    }
    raw = {**f, "amount": close * 1e8, "turnover": close * 0 + 0.04}
    return f, raw, close.rolling(21).count() == 21


def test_market(cfg):
    import pytest

    pytest.importorskip("lightgbm")
    from guanlan.quant.training import install, market, read_model
    from guanlan.selection.engine import Rules

    inputs = sample_panel()
    with cfg.db() as db:
        result, artifact, history = market(db, inputs, Rules())
        assert result["passed"] and len(result["folds"]) == 3
        for segment in result["folds"]:
            assert (
                pd.Timestamp(segment["start"]) - pd.Timestamp(segment["through"])
            ).days > 5
        db.execute(
            "INSERT INTO quant_experiment(request,state,result) VALUES('{}','done','{\"passed\":true}')"
        )
        install(db, 1, "market", inputs[0]["close"].index[-1], artifact, history)
        from guanlan.quant.snapshots import replay
        from guanlan.selection.store import Gap

        model_row = db.execute("SELECT * FROM quant_model WHERE id=1").fetchone()
        assert replay(db, model_row)["predictions"] > 0
        db.execute(
            "UPDATE quant_input_block SET payload=decode('00','hex') WHERE model_id=1 AND ordinal=0"
        )
        with pytest.raises(Gap, match="训练快照损坏"):
            replay(db, model_row)
        db.execute(
            "UPDATE quant_input_block SET payload=%s WHERE model_id=1 AND ordinal=0",
            (artifact.blocks[0],),
        )
        from guanlan.quant.ranking import rank_panel
        from guanlan.quant.strategy import Recipe

        spec = Recipe(
            name="复合",
            kind="混合",
            entry={
                "children": [
                    {"field": "close", "op": ">", "value": 0},
                    {
                        "join": "任一",
                        "children": [
                            {"field": "均价5", "op": ">", "value": "均价20"},
                            {"field": "close", "op": "<", "value": 100},
                        ],
                    },
                ]
            },
            weights=[{"field": "#1"}, {"field": "ROC5", "weight": -1}],
        )
        scores = rank_panel(db, inputs, spec)[0]
        assert str(scores.first_valid_index()) == result["folds"][0]["start"]
        assert scores.iloc[-1].isna().all()
        with db.transaction(force_rollback=True):
            db.execute("DELETE FROM quant_oos WHERE model_id=1")
            with pytest.raises(Gap, match="样本外预测不完整"):
                rank_panel(db, inputs, spec)
        assert (
            read_model(db.execute("SELECT * FROM quant_model").fetchone()) == artifact
        )
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        assert c.post("quant/models/1/release?enabled=true").is_success
        assert c.get("quant").json()["models"][0]["active"]
        assert c.post("quant/models/1/release?enabled=false").is_success


def test_personal(cfg):
    import pytest

    pytest.importorskip("lightgbm")
    from guanlan.quant.factors import BASE
    from guanlan.quant.personal import train
    from guanlan.quant.training import install, market
    from guanlan.selection.engine import Rules
    from guanlan.selection.store import Gap

    with pytest.raises(Gap):
        train([])
    symbol = "SH.600003"
    day = cutoff(datetime.now(ZONE))
    with cfg.db() as db:
        seed(db, day)
        inputs = sample_panel()
        _, artifact, _ = market(db, inputs, Rules())
        db.execute(
            "INSERT INTO quant_experiment(request,state,result) VALUES('{}','done','{\"passed\":true}')"
        )
        history = [
            [i, str(d), 0.0, v, [v * 3] * len(BASE)]
            for i, (d, v) in enumerate(
                zip(
                    inputs[0]["close"].index,
                    np.random.default_rng(21).normal(0, 0.01, 240),
                    strict=True,
                )
            )
        ]
        install(
            db, 1, "market", inputs[0]["close"].index[-1], artifact, {symbol: history}
        )
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success

        def submit():
            return c.post(
                "quant/runs", json={"kind": "personal", "version": 1, "symbol": symbol}
            )

        assert submit().status_code == 409
        assert c.post("quant/models/1/release?enabled=true").is_success
        job = submit().json()["id"]
        assert tick(cfg)
        report = c.get(f"quant/runs/{job}").json()
        assert report["result"]["passed"], report
        assert c.post(f"quant/models/{job}/release?enabled=true").is_success
        selected = c.post("selection/run").json()["id"]
        assert "prediction" not in c.get(f"selection/{selected}").json()["report"]
        assert c.post("quant/models/1/release?enabled=false").is_success
        assert not any(m["active"] for m in c.get("quant").json()["models"])
        assert c.post(f"quant/models/{job}/release?enabled=true").status_code == 409


def test_abandoned_job(cfg, monkeypatch):
    """无锁遗留任务可重新领取，异常报告不能阻塞后续任务。"""
    from guanlan.quant import queue

    with cfg.db() as db:
        db.execute(
            """INSERT INTO quant_experiment(request,state)
            SELECT '{"params":{"kind":"factor"},"rules":{}}',state
            FROM unnest(ARRAY['running','queued']) state"""
        )
    results = iter([{"bad": object()}, {"count": 1}])
    monkeypatch.setattr(queue, "calculate", lambda *args: next(results))
    assert tick(cfg) and tick(cfg) and not tick(cfg)
    with cfg.db() as db:
        assert [
            r["state"]
            for r in db.execute("SELECT state FROM quant_experiment ORDER BY id")
        ] == ["error", "done"]


def test_personal_direct_history():
    """通用预测变化不能改变个股拟合，缺列样本须拒绝。"""
    import pytest

    pytest.importorskip("lightgbm")
    from guanlan.quant.factors import BASE
    from guanlan.quant.personal import train
    from guanlan.selection.store import Gap

    rows = [
        [i, str(i), None if i < 80 else 0.0, (i % 2) * 0.02, [i % 2] * len(BASE)]
        for i in range(160)
    ]
    with pytest.raises(Gap, match="重新训练"):
        train([r[:4] for r in rows])
    report, model, _ = train(rows)
    assert report["passed"]
    for r in rows:
        r[2] = 0.03
    assert train(rows)[1] == model


def test_independent_workflow(cfg, monkeypatch):
    """训练、同系列发布、重训、订阅与信号回测完整链路。"""
    import pytest

    pytest.importorskip("lightgbm")
    from guanlan.backtesting import data
    from guanlan.quant.plans import schedule

    monkeypatch.setattr(
        data,
        "panel",
        lambda db, end, rules, size: sample_panel(
            241 if str(end) > "2023-08-28" else 240
        ),
    )
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success

        def run(params):
            r = c.post("quant/runs", json=params)
            assert r.status_code == 202, r.text
            assert tick(cfg)
            rec = c.get(f"quant/runs/{r.json()['id']}").json()
            assert rec["state"] == "done", rec["error"]
            return rec

        body = {
            "kind": "market",
            "end": "2023-08-28",
            "days": 240,
            "learning": {
                "series": "动量",
                "algorithm": "Ridge",
                "features": ["ROC5", "MA10"],
                "horizon": 3,
            },
        }
        assert c.post("quant/plans?name=demo&interval=7", json=body).is_success
        assert (
            c.post(
                "quant/runs", json={**body, "learning": {"features": ["ROC5", "ROC5"]}}
            ).status_code
            == 422
        )
        for series in ["短线", "动量"]:
            rec = run({**body, "learning": {**body["learning"], "series": series}})
            assert rec["result"]["passed"]
            assert c.post(f"quant/models/{rec['id']}/release?enabled=true").is_success
        assert sum(m["active"] for m in c.get("quant").json()["models"]) == 2
        version = rec["id"]
        assert c.post(f"quant/models/{version}/replay").json()["verified"]
        assert c.post(f"quant/scenes?name=test&version={version}&topk=4").is_success
        run({"kind": "signal", "version": version, "end": "2023-08-29"})
        assert len(c.get("quant/scenes?name=test").json()["result"]["values"]) == 4
        result = run(
            {
                "kind": "portfolio",
                "version": version,
                "n_drop": 2,
                "rules": {"limit": 5},
            }
        )["result"]
        assert result["metric"]["blocked"] > 0 and result["metric"]["net"] is None
        from datetime import date

        from guanlan.quant.plans import schedule_signals

        for scene in ("first", "second"):
            assert c.post(
                f"quant/scenes?name={scene}&version={version}&automatic=true"
            ).is_success
        with cfg.db() as db:
            day = date(2023, 8, 30)
            db.execute(
                "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','fixture','{}','succeeded')"
            )
            db.execute(
                """INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
            SELECT m,%s,%s,'csv',m,1,true FROM unnest(ARRAY['SH','SZ']) m""",
                (day, day),
            )
            schedule_signals(db, day)
            schedule_signals(db, day)
            assert (
                db.execute(
                    "SELECT count(*) n FROM quant_experiment WHERE request ? 'scheduled'"
                ).fetchone()["n"]
                == 1
            )
        assert tick(cfg)
        assert c.post(f"quant/models/{version}/release?enabled=false").is_success
        assert c.get("quant/scenes?name=test").json() is None
        with cfg.db() as db:
            d = db.execute("SELECT next_run FROM quant_plan").fetchone()["next_run"]
            schedule(db, d)
            schedule(db, d)
            assert (
                db.execute(
                    "SELECT count(*) n FROM quant_experiment WHERE state='queued'"
                ).fetchone()["n"]
                == 1
            )


def test_segments_and_dropout():
    """固定分段隔离、二分类和换仓方向。"""
    import pytest

    pytest.importorskip("lightgbm")
    from guanlan.backtesting.dropout import orders
    from guanlan.quant.configuration import Learning
    from guanlan.quant.training import market
    from guanlan.selection.engine import Rules

    spec = Learning(
        target="up",
        features=["ROC5", "MA10"],
        segments={
            "train": ["2023-01-01", "2023-04-01"],
            "valid": ["2023-04-02", "2023-05-15"],
            "test": ["2023-05-16", "2023-08-28"],
        },
    )
    result, artifact, history = market(None, sample_panel(), Rules(), spec)
    import json

    assert (
        json.loads(json.dumps(artifact))["learning"]["segments"]["test"][0]
        == "2023-05-16"
    )
    assert [x["segment"] for x in result["folds"]] == ["valid", "test"]
    assert all(
        r[1] >= "2023-05-16" and 0 <= r[2] <= 1
        for rows in history.values()
        for r in rows
    )
    assert orders({"A", "B"}, {"A": 1, "B": 2, "C": 3, "D": 4}, 2, 1) == (["A"], ["D"])
    assert orders({"A", "B"}, {"A": 3, "B": 4, "C": 2}, 2, 1) == ([], [])


def test_accounting():
    """同日收盘的风控指令只能次日卖出，费用双边入账。"""
    import pytest
    from guanlan.backtesting.dropout import backtest
    from guanlan.quant.configuration import Experiment

    days = pd.date_range("2025-01-01", periods=4).date
    fields = {
        k: pd.DataFrame({"A": v}, index=days)
        for k, v in {"open": [10, 10, 9, 8], "close": [10, 9, 8, 7]}.items()
    }

    class Quotes:
        def facts(self, *args, **kwargs):
            return [
                {"symbol": "A", "business_date": day, "up": 15, "down": 6}
                for day in days
            ]

    req = Experiment(
        kind="portfolio",
        account=1010,
        cost=100,
        close_cost=100,
        n_drop=1,
        grid=["5/2"],
        stop=5,
    )
    result = backtest(
        Quotes(), (fields, fields, None), {d: {"A": 1} for d in days[:-1]}, req, 1
    )
    assert result["fees"] == pytest.approx(19)
    assert result["curve"][-1]["cash"] == pytest.approx(891)
    assert result["stopped"] == str(days[1])
    assert len(result["grid"]) == 2 and result["trades"][1][0] == str(days[2])
    assert result["monthly"]["2025-01"] == pytest.approx(result["net"])


def test_strategy_matching():
    """前一日容量、整手、限价与双边费率。"""
    from guanlan.backtesting.strategy import match
    from guanlan.quant.configuration import Experiment

    req = Experiment(kind="strategy", cost=3)
    assert match(req, "SH.600001", "买入", 10, 10, 50000, 20000, 0)[0] == 0
    qty, price, fee, state = match(req, "SH.600001", "买入", 10, 11, 35000, 20000, 0)
    assert qty == 300 and price == 10 and fee > 5 and state == "部分成交"
    assert match(req, "SH.688001", "买入", 10, 11, 15000, 20000, 0)[0] == 0
    assert match(req, "SH.600001", "卖出", 10, 9, 35000, 0, 50)[0] == 50


def test_tree_roundtrip():
    """模型与安全文本恢复后的分类、回归推理结果一致。"""
    import pytest
    from guanlan.quant.configuration import Learning

    pytest.importorskip("xgboost")
    pytest.importorskip("catboost")
    from guanlan.quant.learner import export_model, fit, score

    x = np.random.default_rng(41).normal(size=(120, 2))
    for algorithm in ["CatBoost", "XGBoost"]:
        for target in ["up", "return"]:
            spec = Learning(
                algorithm=algorithm, target=target, features=["ROC5", "MA5"], trees=5
            )
            model = fit(
                x, (x[:, 0] > 0).astype(float) if target == "up" else x[:, 0], spec
            )
            payload, _, importance = export_model(model, spec)
            assert len(importance) == 2
            assert np.allclose(score(payload, x), score(model, x), atol=1e-6)


def test_disclosure_and_costs():
    """披露当日不回填因子，历史税率由实际成交日选择。"""
    from datetime import date

    from guanlan.backtesting.strategy import match
    from guanlan.quant.configuration import Experiment
    from guanlan.quant.supplement import supplement

    inputs = sample_panel(45)

    class Source:
        def execute(self, *_):
            return [
                {
                    "symbol": "SH.600000",
                    "report_period": date(2022, 12, 31),
                    "extra": {"filing_date": "2023-01-05"},
                    "roe": 0.23,
                }
            ]

    supplement(Source(), inputs, ["FIN.roe"])
    col = inputs[0]["FIN.roe"]["SH.600000"]
    assert col.iloc[:5].isna().all() and col.iloc[5] == 0.23
    args = (Experiment(kind="strategy"), "SH.600001", "卖出", 10, 9, 100000, 0, 1000)
    assert np.isclose(
        match(*args, date(2023, 8, 25))[2] - match(*args, date(2023, 8, 28))[2], 5
    )


def test_entitlements():
    """分红派付前只计应收，除权对价不重复换算持股。"""
    from datetime import date

    from guanlan.backtesting.actions import Entitlements

    d, pay, end = date(2024, 1, 2), date(2024, 1, 5), date(2024, 1, 8)
    symbol = "SH.600001"
    event = {
        "cash_per_share": 1,
        "bonus_ratio": 0.1,
        "transfer_ratio": 0,
        "rights_ratio": 0,
        "split_factor": None,
        "tradable": "2024-01-04",
        "pay_date": pay,
    }
    book = Entitlements(({(d, symbol): [event]}, {(end, symbol): 9}))
    raw = {
        "listed": pd.DataFrame({symbol: [True, True, False]}, index=[d, pay, end]),
        "open": pd.DataFrame({symbol: [10, 10, 10]}, index=[d, pay, end]),
    }
    fields = {"open": raw["open"] * 1.2}
    held = {symbol: {"qty": 100, "cost": 1200, "ratio": 1}}
    assert book.settle(d, held, raw, fields) == (0, set())
    assert book.pending[pay] == 100 and held[symbol]["qty"] == 110
    assert book.settle(pay, held, raw, fields) == (100, set())
    assert book.settle(end, held, raw, fields) == (990, {symbol})


def test_processors_and_rebalance():
    """截面仅使用可选证券。周、月调仓以收盘信号日为界。"""
    from guanlan.backtesting.strategy import rebalance
    from guanlan.quant.configuration import Learning
    from guanlan.quant.strategy import Recipe
    from guanlan.quant.training import features

    inputs = sample_panel(50)
    f, _, eligible = inputs
    f["close"].iloc[-1, 0] = np.nan
    spec = Learning(features=["ROC5"], transform="标准化", missing="截面中位数")
    values = features(f, spec.features, spec=spec, eligible=eligible)
    assert np.isfinite(values[-1]).all() and np.isclose(
        values[-1, 0, 0], np.median(values[-1, :, 0])
    )
    days = pd.to_datetime(["2024-03-29", "2024-04-01", "2024-04-02", "2024-04-08"]).date
    for cadence, flags in [
        ("每周", [True, True, False, True]),
        ("每月", [True, True, False, False]),
    ]:
        recipe = Recipe(kind="规则", name="日历", cadence=cadence)
        assert [rebalance(days, i, recipe) for i in range(4)] == flags


def test_feature_diagnostics():
    """训练后数据不影响原始列统计；异常公式不进入计算。"""
    import pytest
    from guanlan.quant.configuration import Handler, Segments
    from guanlan.quant.custom import Custom
    from guanlan.quant.diagnostics import diagnose

    for expr in (
        "close.shift(-1)",
        "ts_delay(close,-2)",
        "x",
        "open/0",
        "__import__('os')",
    ):
        with pytest.raises(ValueError):
            Custom(code="bad", description="测试", formula=expr)
    days = pd.date_range("2024-01-01", periods=100).date
    close = pd.DataFrame({"a": np.arange(1.0, 101.0)}, index=days)
    eligible = close.gt(0)
    spec = Handler(
        features=[
            "X.a=close",
            "X.b=close*1",
            "X.c=close/close",
            "X.d=ts_delay(close,55)",
        ]
    )
    result = diagnose(({"close": close}, None, eligible), spec)
    assert result["observations"] == 42
    assert "重复 X.a=close" in result["rows"][1]["flags"]
    assert "常量" in result["rows"][2]["flags"]
    assert result["rows"][3]["coverage"] == 0
    close.iloc[42:] = 12345
    assert diagnose(({"close": close}, None, eligible), spec) == result
    spec.segments = Segments(
        train=(days[2], days[35]), valid=(days[36], days[65]), test=(days[66], days[-1])
    )
    assert diagnose(({"close": close}, None, eligible), spec)["observations"] == 29


def test_diagnostic_uses_first_usable_split():
    """末尾缺行情时，首折边界提前，诊断不得读入首折样本外值。"""
    from guanlan.quant.configuration import Handler
    from guanlan.quant.diagnostics import diagnose

    close = pd.DataFrame(np.ones((100, 31)))
    close.iloc[70:] = np.nan
    eligible = pd.DataFrame(True, index=close.index, columns=close.columns)
    report = diagnose(
        ({"close": close}, None, eligible), Handler(features=["X.price=close"])
    )
    assert report["end"] == "29"
    assert report["observations"] == 30 * 31


def test_factor_input_matches():
    """按训练池计数，保留零值，过滤无穷值和池外观测。"""
    from guanlan.quant.configuration import Handler
    from guanlan.quant.coverage import dependencies, measure
    from guanlan.quant.custom import Custom, preview

    key = Custom(code="Quality", description="质量估值", formula="roa/ps").key
    spec = Handler(features=[key, "X.rev=revenue_yoy+close"])
    assert (
        len(
            preview(Custom(code="Y", description="增长", formula="revenue_yoy"))[
                "sample"
            ]
        )
        == 3
    )
    fields = {
        k: pd.DataFrame({"a": [1.0, 0.0, np.inf], "b": [1.0, 2.0, 3.0]})
        for k in ("close", "FIN.roa", "VAL.ps", "FIN.revenue_yoy")
    }
    pool = pd.DataFrame({"a": [True, True, True], "b": [False] * 3})
    rows = {r["key"]: r for r in dependencies(spec)}
    assert rows["FIN.roa"]["users"] == [key]
    assert rows["close"]["users"] == [spec.features[1]]
    assert compute(key, fields).iloc[0, 0] == 1
    report = measure(spec, fields, pool, None)
    assert report["VAL.ps"]["valid"] == 2
    assert [s["value"] for s in report["FIN.roa"]["samples"]] == ["1.0", "0.0", None]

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
        seed(db, day, 60)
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

"""使用合成行情验证开源算子和本地量化队列。"""

from datetime import datetime

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.market.windows import ZONE, cutoff
from guanlan.quant.api import tick
from guanlan.quant.factors import ALPHA101, QLIB, compute, registry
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
            req = c.post("quant/runs", json={"kind": kind, "days": 50})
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

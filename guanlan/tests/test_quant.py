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

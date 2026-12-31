"""通过真实 MCP 传输验证观澜研究令牌、候选入库和幂等边界。"""

from fastapi.testclient import TestClient
from guanlan import service
from guanlan.api import create_app


def test_agent(cfg, monkeypatch):
    with cfg.db() as db:
        token, other, browser, probe = [
            service.issue(db, s) for s in ("quant", "quant", "browser", "probe")
        ]
    with TestClient(create_app(cfg)) as c:

        def call(name, args, key=token):
            return c.post(
                "/mcp/quant",
                headers={
                    "host": "localhost:8710",
                    "Authorization": "Bearer " + key,
                    "accept": "application/json, text/event-stream",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": args},
                },
            )

        def result(name, args):
            data = call(name, args).json()["result"]
            assert not data["isError"], data
            return data["structuredContent"]

        for key in (browser, probe, ""):
            assert call("factor_catalog", {}, key).status_code == 401
        assert (
            c.post("/mcp", headers={"Authorization": "Bearer " + token}).status_code
            == 401
        )
        assert "market_cap" in result("factor_catalog", {"query": "ROC20"})["fields"]
        candidate = {
            "candidate": {
                "code": "FlowLag5",
                "description": "资金排名与收益差",
                "formula": "cs_rank(ts_sum(main_net_inflow,5)/market_cap)-cs_rank(close/ts_delay(close,5)-1)",
            }
        }
        batch = result(
            "preview_factor",
            {
                "candidate": {
                    "code": "Vol",
                    "formula": "volume/ts_mean(volume,{n})",
                    "description": "{n}日量比",
                    "windows": [5, 10, 5],
                }
            },
        )
        assert [x["key"] for x in batch["candidates"]] == [
            "X.Vol5=volume/ts_mean(volume,5)",
            "X.Vol10=volume/ts_mean(volume,10)",
        ]
        preview = result("preview_factor", candidate)
        assert preview["synthetic"] and all(v is not None for v in preview["sample"])
        assert not result("factor_catalog", {"query": "FlowLag5"})["items"]
        study = {"study": {"request_id": "r1", "features": [preview["key"], "ROC5"]}}
        job = result("research_factors", study)["id"]
        assert result("research_factors", study)["id"] == job
        assert result("factor_result", {"job_id": job})["state"] == "queued"
        assert call("factor_result", {"job_id": job}, other).json()["result"]["isError"]
        from guanlan.quant.queue import tick
        from test_quant import sample_panel

        panel = sample_panel()
        f = panel[0]
        f["FLOW.net"] = f["volume"].diff()
        f["VAL.market_cap"] = f["close"] * 1e6
        monkeypatch.setattr("guanlan.backtesting.data.panel", lambda *args: panel)
        assert tick(cfg)
        summary = result("factor_result", {"job_id": job})
        assert summary["state"] == "done", summary
        assert summary["result"]["tried"] == 2
        assert summary["parameters"]["features"][0] == preview["key"]
        study["study"]["days"] = 150
        assert call("research_factors", study).json()["result"]["isError"]
        record = result("create_factor", candidate)
        assert result("create_factor", candidate) == record
        assert (
            result("factor_catalog", {"query": "FlowLag5"})["items"][0]["key"]
            == preview["key"]
        )
        draft = {
            "candidate": {
                "name": "短线",
                "scenario": "资金与趋势",
                "features": ["ROC5", "MA20"],
                "weights": [{"field": "ROC5", "weight": -2}],
            }
        }
        version = result("create_factor_set", draft)["set_id"]
        assert result("create_factor_set", draft) == {"set_id": version, "reused": True}
        assert call("create_factor_set", draft, browser).status_code == 401
        for bad in (["MA20"], ["ROC5", "ROC5"], ["dragon.A01"]):
            invalid = {"candidate": {**draft["candidate"], "features": bad}}
            assert call("create_factor_set", invalid).json()["result"]["isError"]
        params = {
            "study": {
                "request_id": "set",
                "set_id": version,
                "features": ["MA20", "ROC5"],
            }
        }
        assert call("research_factors", params).json()["result"]["isError"]
        params["study"]["features"].reverse()
        saved = result("research_factors", params)
        assert tick(cfg)
        weighted = result("factor_result", {"job_id": saved["id"]})["result"][
            "weighted"
        ]
        assert "ic" in weighted and "icir" in weighted
        params["study"].update(request_id="diagnose", mode="diagnostic", horizon=3)
        diagnostic = result("research_factors", params)
        assert tick(cfg)
        report = result("factor_result", {"job_id": diagnostic["id"]})
        assert report["state"] == "done", report
        assert "labels" not in report["result"]
        assert "preview" not in report["result"]["rows"][0]
        assert len(report["result"]["matrix"]) == 2
        c.headers["X-Guanlan"] = "1"
        assert c.post("/api/v1/login", json={"password": "test-password"}).is_success
        runs = c.get(f"/api/v1/quant/sets/{version}/runs").json()
        assert [r["id"] for r in runs] == [diagnostic["id"], saved["id"]]
        assert (
            c.post(
                "/api/v1/quant/runs",
                json={
                    "kind": "study",
                    "set_id": version,
                    "learning": {"features": ["ROC5"]},
                },
            ).status_code
            == 422
        )
        with cfg.db() as db:
            db.execute("DELETE FROM access_key")
        assert call("factor_catalog", {}).status_code == 401


def test_library_extensions():
    import numpy as np
    from guanlan.quant.factors import compute, registry
    from guanlan.quant.library import ALIASES, requirements
    from test_quant import sample_panel

    items = registry()
    assert len([k for k in items if k.startswith("GTJA.")]) == 191
    assert all("alpha" + str(i) in items for i in range(1, 102))
    assert len(ALIASES) == 13
    f, raw, _ = sample_panel(310)
    c = f["close"]
    f["sector"] = c * 0 + np.arange(c.shape[1]) % 4
    # 持续趋势样本的成交量与价格完全共线，行业内时序相关需独立成交量。
    f["volume"] = c * 0 + np.random.default_rng(13).lognormal(12, 1, c.shape)
    f["VAL.market_cap"] = c * 1e7
    f["FLOW.net"] = raw["amount"] * 0.01
    assert np.allclose(compute("GTJA.014", f).iloc[7], c.diff(5).iloc[7])
    for key in (
        "alpha48",
        "alpha56",
        "alpha100",
        "GTJA.165",
        "GTJA.183",
        "RISK.HURST100",
        "SECTOR.RANK20",
        "LIMIT.STREAK",
    ):
        f["limit"] = (c.diff() > 0).astype(float)
        assert compute(key, f).notna().any().any(), key
    custom = "X.Flow=cs_rank(ts_sum(main_net_inflow,5)/market_cap)"
    assert requirements(custom) == {"FLOW.net", "VAL.market_cap"}
    assert compute(custom, f).notna().any().any()
    assert np.allclose(compute("FLOW.NET5", f).iloc[-1], f["FLOW.net"].tail().sum())


def test_study_split_and_ablation():
    import json

    from guanlan.quant.configuration import Experiment
    from guanlan.quant.study import analyze
    from test_quant import sample_panel

    data = sample_panel()
    spec = Experiment(
        kind="mine", learning={"features": ["ROC20", "MA10", "A360.CLOSE20"]}
    )
    report = analyze(data, spec)
    json.dumps(report, allow_nan=False)
    assert report["tried"] == 3 and report["combination"] is not None
    assert sum("increment" in x for x in report["rows"]) == 2
    assert report["boundary"] == str(data[2].index[168])
    data[0]["close"].iloc[168:] *= 2
    other = analyze(data, spec)
    assert [r["development"] for r in report["rows"]] == [
        r["development"] for r in other["rows"]
    ]
    assert (
        analyze(data, Experiment(kind="monitor", learning={"features": ["ROC20"]}))[
            "rows"
        ][0]["holdout"]["n"]
        == 20
    )

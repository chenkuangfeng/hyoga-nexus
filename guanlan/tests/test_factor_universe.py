"""用隔离数据库与合成行情验证因子范围和模板执行链。"""

from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.quant.queue import tick
from test_quant import sample_panel


def test_strategy_templates(cfg, monkeypatch):
    """所有模板均可保存、选股和回放。模拟面板没有涨跌停报价，不断言成交收益。"""
    inputs = sample_panel(100)
    inputs[1]["age"] = inputs[2] * 0 + 300
    monkeypatch.setattr("guanlan.backtesting.data.panel", lambda *args: inputs)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        drafts = c.get("quant").json()["strategy_templates"]
        assert len({d["name"] for d in drafts}) == 6
        for draft in drafts:
            version = c.post("quant/recipes", json=draft).json()["id"]
            for kind in ("pick", "strategy"):
                resp = c.post(
                    "quant/runs",
                    json={
                        "kind": kind,
                        "recipe_id": version,
                        "days": 100,
                        "execution": {"engine": "快速"},
                    },
                )
                assert resp.status_code == 202, resp.text
                assert tick(cfg)
                row = c.get(f"quant/runs/{resp.json()['id']}").json()
                assert row["state"] == "done", (draft["name"], row["error"])
                if kind == "pick" and draft["name"] == "低波动动量":
                    assert len(row["result"]["picks"]) == 10


def test_factor_pool(cfg, monkeypatch):
    """入队冻结范围，后续清空自选不改变因子样本，少于三十只拒绝截面检验。"""
    inputs = sample_panel(150)
    monkeypatch.setattr("guanlan.backtesting.data.panel", lambda *args: inputs)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        with cfg.db() as db:
            db.execute(
                "INSERT INTO watchlist_item(symbol,market) VALUES ('SH.600000','SH')"
            )
        for kind in ("factor", "study", "monitor", "mine", "diagnostic"):
            resp = c.post(
                "quant/runs",
                json={
                    "kind": kind,
                    "pool": {"scope": "watch"},
                    "days": 150,
                    "learning": {"features": ["ROC5", "ROC20"]},
                },
            )
            assert resp.status_code == 202, resp.text
        with cfg.db() as db:
            db.execute("DELETE FROM watchlist_item")
            rows = db.execute(
                "SELECT id,request FROM quant_experiment ORDER BY id"
            ).fetchall()
            assert all(r["request"]["pool"]["symbols"] == ["SH.600000"] for r in rows)
        for row in rows:
            assert tick(cfg)
            rec = c.get(f"quant/runs/{row['id']}").json()
            if row["request"]["params"]["kind"] != "diagnostic":
                assert rec["state"] == "error" and (
                    "截面" in rec["error"] or "样本不足" in rec["error"]
                ), rec["error"]
            else:
                assert rec["state"] == "done", rec["error"]


def test_event_pool(monkeypatch):
    """被排除的上榜股不能进入事件秩相关，亦不用于凑足五只。"""
    from datetime import date
    from types import SimpleNamespace

    import pytest
    from guanlan.quant import event_panel
    from guanlan.quant.configuration import Experiment
    from guanlan.selection.store import Gap

    day = date(2024, 3, 1)
    items = [
        {
            "day": day,
            "symbol": f"SH.60000{i}",
            "features": [i],
            "profit": i if i < 5 else -10,
            "eligible": True,
        }
        for i in range(6)
    ]
    monkeypatch.setattr(
        event_panel, "Source", lambda *args: SimpleNamespace(days=[day])
    )
    monkeypatch.setattr(event_panel, "load", lambda source: (None,) * 8)
    monkeypatch.setattr(event_panel, "walk", lambda *args: (items,))
    req = Experiment(kind="factor", factor="dragon." + event_panel.CATALOG[0]["id"])
    selected = {"scope": "symbols", "symbols": [r["symbol"] for r in items[:5]]}
    assert event_panel.report(None, None, req, selected)["rank_ic"] == pytest.approx(1)
    selected["symbols"].pop()
    with pytest.raises(Gap, match="五个"):
        event_panel.report(None, None, req, selected)

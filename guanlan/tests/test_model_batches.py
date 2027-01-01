"""模型定义、范围冻结、分组预测及补训的隔离数据库回归。"""

import pytest
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.quant.queue import tick
from guanlan.quant.signals import generate
from test_quant import sample_panel


@pytest.mark.parametrize("mode", ["stock", "industry", "unified"])
def test_batch(cfg, monkeypatch, mode):
    inputs = sample_panel()
    dates = inputs[2].index
    names = list(inputs[2].columns)
    monkeypatch.setattr("guanlan.backtesting.data.panel", lambda *a: inputs)
    monkeypatch.setattr(
        "guanlan.quant.ranking.industries",
        lambda db, days: {
            d: {s[3:]: str(j % 2) for j, s in enumerate(names)} for d in days
        },
    )
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        dataset = c.post(
            "quant/datasets",
            json={
                "name": "测试",
                "rules": {},
                "days": 240,
                "end": str(dates[-1]),
                "pool": {"scope": "symbols", "symbols": names[:4] + ["SH.688888"]},
                "learning": {"features": ["ROC5", "MA20"], "target": "return"},
            },
        ).json()["id"]
        body = {
            "name": "test",
            "algorithm": "Ridge",
            "batch": {
                "dataset_id": dataset,
                "mode": mode,
            },
        }
        q = c.post("quant/definitions?train=true", json=body)
        assert q.is_success, q.text
        job = q.json()["id"]
        assert c.post("quant/definitions", json=body).status_code == 409
        assert (
            c.post(
                "quant/definitions?edit=true", json={**body, "interval": 5}
            ).status_code
            == 422
        )
        assert tick(cfg)
        row = c.get(f"quant/runs/{job}").json()
        assert row["state"] == "done", row["error"]
        result = row["result"]
        assert result["completed"] == {"stock": 4, "industry": 2, "unified": 1}[mode], (
            result
        )
        evaluation = result["evaluation"]
        assert evaluation["rank_ic"] == result["rank_ic"]
        assert evaluation["rank_icir"] == result["icir"]
        assert evaluation["portfolio"]["blocked"] > 0
        run = c.get("quant/definitions").json()["runs"][0]
        assert run["id"] == job
        assert run["evaluation_id"] == evaluation["identity"]
        assert run["ic"] == evaluation["ic"]
        assert run["preference"]["score"] is None
        assert "top10" in run["preference"]["missing"]
        assert c.get("quant/definitions?max_drawdown=101").status_code == 422
        with cfg.db() as db:
            db.execute("UPDATE quant_model SET active=true WHERE id=%s", (job,))
            values = generate(db, sample_panel(241), job)["values"]
            assert set(values) == set(names[:4])
            assert (
                db.execute(
                    "SELECT count(*) n FROM quant_oos WHERE model_id=%s", (job,)
                ).fetchone()["n"]
                == 4
            )
        # 回测必须只读样本外样本，不依赖当天推理和启用状态。
        assert c.post(f"quant/models/{job}/release?enabled=false").is_success
        replay = c.post(
            "quant/runs",
            json={
                "kind": "portfolio",
                "version": job,
                "rules": {"limit": 3},
                "n_drop": 1,
            },
        )
        assert replay.status_code == 202, replay.text
        assert tick(cfg)
        report = c.get("quant/runs/" + str(replay.json()["id"])).json()
        assert report["state"] == "done", report["error"]
        assert report["result"]["metric"]["blocked"] > 0
        key = result["groups"][0]["key"]
        new = c.post(f"quant/runs/{job}/retry", json=[key]).json()["id"]
        assert tick(cfg)
        assert (
            c.get(f"quant/runs/{new}").json()["result"]["completed"]
            == result["completed"]
        )
        retrained = c.get(f"quant/runs/{new}").json()["result"]["evaluation"]
        assert retrained["identity"] == evaluation["identity"]
        assert retrained["decay"] == evaluation["decay"]
        ranked = c.get("quant/definitions?max_drawdown=15").json()["runs"][0]
        assert ranked["preference"]["reused"]
        assert ranked["preference"]["group_id"] == job
        assert c.post(f"quant/datasets/{dataset}/preview").status_code == 202
        assert tick(cfg)
        record = c.get("quant").json()["datasets"][0]
        assert record["preview_state"] == "done"
        preview = c.get("quant/runs/" + str(record["preview_id"])).json()["result"]
        assert preview["preview_summary"]["stocks"] == 4
        assert len(preview["rows"][0]["quantiles"]) == 3


def test_schedule_freezes_dynamic_watchlist(cfg):
    """休市不推进，到达间隔时采样自选名单，同日调度不会重复。"""
    from datetime import date

    from guanlan.quant.plans import schedule

    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        dataset = c.post(
            "quant/datasets",
            json={
                "name": "滚动",
                "pool": {"scope": "watch"},
                "rules": {},
                "days": 240,
                "learning": {"features": ["ROC5"], "target": "return"},
            },
        ).json()["id"]
        body = {
            "name": "watch",
            "interval": 2,
            "algorithm": "Ridge",
            "batch": {"dataset_id": dataset, "mode": "stock"},
        }
        assert c.post("quant/definitions", json=body).is_success
        with cfg.db() as db:
            db.execute("UPDATE quant_plan SET next_run='2023-08-01'")
            db.execute(
                "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','fixture','{}','succeeded')"
            )
            db.execute(
                "INSERT INTO watchlist_item(symbol,market) VALUES ('SH.600000','SH')"
            )
            for d in (2, 4, 7, 8):
                day = date(2023, 8, d)
                db.execute(
                    """INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
                SELECT m,%s,%s,'csv',m||%s,1,true FROM unnest(ARRAY['SH','SZ']) m""",
                    (day, day, str(day)),
                )
            schedule(db, date(2023, 8, 3))
            assert not db.execute("SELECT id FROM quant_experiment").fetchone()
            schedule(db, date(2023, 8, 4))
            schedule(db, date(2023, 8, 4))
            db.execute("DELETE FROM watchlist_item")
            db.execute(
                "INSERT INTO watchlist_item(symbol,market) VALUES ('SZ.000001','SZ')"
            )
            schedule(db, date(2023, 8, 8))
            rows = db.execute(
                "SELECT request FROM quant_experiment ORDER BY id"
            ).fetchall()
            assert [
                r["request"]["params"]["learning"]["batch"]["pool"]["symbols"]
                for r in rows
            ] == [["SH.600000"], ["SZ.000001"]]


def test_dragon_universe(cfg):
    """窗口跨休市及无事件交易日，首日含此前上榜者且不得提前纳入后续事件。"""
    from datetime import date, timedelta

    import pandas as pd
    from guanlan.quant.batch import base_pool
    from guanlan.quant.configuration import Pool
    from test_dragon import seed

    end = date(2025, 1, 10)
    dates = [end - timedelta(days=i) for i in [4, 2, 1, 0]]
    frame = pd.DataFrame(True, index=dates, columns=["SH.600001", "SZ.000001"])
    with cfg.db() as db:
        seed(db, end)
        db.execute(
            "UPDATE trade_calendar SET is_open=false WHERE business_date=%s",
            (end - timedelta(days=3),),
        )
        db.execute(
            "DELETE FROM lhb_event WHERE business_date NOT IN (%s,%s)", (dates[0], end)
        )
        for n, expected in [
            (1, [True, False, False, True]),
            (2, [True, True, False, True]),
        ]:
            out = base_pool(db, ({}, {}, frame), Pool(scope="dragon", dragon_days=n))
            assert out.iloc[:, 0].tolist() == expected
            assert not out.iloc[:, 1].any()
        assert base_pool(
            db, ({}, {}, frame.iloc[1:]), Pool(scope="dragon", dragon_days=2)
        ).iloc[0, 0]


def test_universe_options(cfg):
    """检查本地目录、空分组保护、固定名单及模型禁止二次覆盖。"""
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        with cfg.db() as db:
            group = db.execute(
                "INSERT INTO watchlist_group(name,sort_order) VALUES ('样本',1) RETURNING id"
            ).fetchone()["id"]
        assert {"label": "样本", "value": group} in c.get("quant/universes").json()[
            "groups"
        ]
        body = {
            "name": "分组",
            "learning": {"features": ["ROC5"]},
            "rules": {},
            "days": 180,
            "pool": {"scope": "watch", "groups": [group], "fixed": True},
        }
        assert c.post("quant/datasets", json=body).status_code == 422
        with cfg.db() as db:
            db.execute(
                "INSERT INTO watchlist_item(symbol,market) VALUES ('SH.600000','SH'),('SH.600001','SH')"
            )
            db.execute(
                "INSERT INTO watchlist_item_group(symbol,group_id) VALUES ('SH.600001',%s)",
                (group,),
            )
        version = c.post("quant/datasets", json=body).json()["id"]
        assert c.get("quant").json()["datasets"][0]["body"]["pool"]["symbols"] == [
            "SH.600001"
        ]
        assert (
            c.post(
                "quant/definitions",
                json={
                    "name": "范围",
                    "batch": {"dataset_id": version, "scope": "watch"},
                },
            ).status_code
            == 422
        )
        for days in (0, 251, True):
            assert (
                c.post(
                    "quant/datasets",
                    json={**body, "pool": {"scope": "dragon", "dragon_days": days}},
                ).status_code
                == 422
            )

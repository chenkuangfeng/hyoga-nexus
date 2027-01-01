"""训练、因子分析清理及任务与版本编号一致性。"""

from fastapi.testclient import TestClient
from guanlan.api import create_app
from psycopg.types.json import Jsonb


def test_failed_research(cfg):
    with cfg.db() as db:

        def create(kind, state="error", result=None, **extra):
            params = {
                "kind": kind,
                "set_id": 8,
                "learning": {
                    "series": "测试",
                    "target": "return",
                    "batch": {"dataset_id": 1, "mode": "unified"},
                },
            }
            return db.execute(
                "INSERT INTO quant_experiment(request,state,result) VALUES(%s,%s,%s) RETURNING id",
                (
                    Jsonb({"params": params, **extra}),
                    state,
                    Jsonb(result) if result is not None else None,
                ),
            ).fetchone()["id"]

        failed = [
            create(k)
            for k in (
                "market",
                "personal",
                "factor",
                "study",
                "diagnostic",
                "mine",
                "monitor",
            )
        ]
        empty = create("market", "done", {"completed": 0})
        source = create("market", "done", {"completed": 0})
        child = create("market", "queued", retry=source)
        linked = create("factor")
        db.execute(
            "INSERT INTO quant_agent_job VALUES('test','req',%s,'{}')", (linked,)
        )
        model = create(
            "market", "done", {"completed": 1, "groups": [{}], "passed": False}
        )
        db.execute(
            "INSERT INTO quant_model(id,scope,through,artifact,digest) VALUES(%s,'market:测试',CURRENT_DATE,'{}','test')",
            (model,),
        )
        protected = [
            source,
            child,
            linked,
            model,
            create("portfolio"),
            *[create("factor", s) for s in ("queued", "running", "cancelled", "done")],
        ]
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.delete(f"quant/runs/{failed[0]}").status_code == 401
        assert c.post("login", json={"password": "test-password"}).is_success
        jobs = c.get("quant").json()["jobs"]
        assert {r["id"] for r in jobs if r.get("can_delete")} == {*failed, empty}
        runs = {r["id"]: r for r in c.get("quant/definitions").json()["runs"]}
        assert runs[model]["model_id"] == model
        assert runs[empty]["can_delete"] and runs[empty]["model_id"] is None
        assert any(r.get("can_delete") for r in c.get("quant/sets/8/runs").json())
        for job in protected:
            assert c.delete(f"quant/runs/{job}").status_code == 409
        for job in [*failed, empty]:
            assert c.delete(f"quant/runs/{job}").json() == {"id": job}
            assert c.get(f"quant/runs/{job}").status_code == 404
            assert c.delete(f"quant/runs/{job}").status_code == 404
        assert {r["id"] for r in c.get("quant").json()["jobs"]} == set(protected)
    with cfg.db() as db:
        assert (
            db.execute(
                "SELECT count(*) n FROM audit WHERE action='quant.delete_failed'"
            ).fetchone()["n"]
            == len(failed) + 1
        )

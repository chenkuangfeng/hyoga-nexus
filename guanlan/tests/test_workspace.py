"""使用专用 PostgreSQL 空库，所有测试在独立 schema 内迁移。"""

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from guanlan import jobs, service
from guanlan.api import create_app


def test_access_and_plan(cfg, local_plan):
    with TestClient(create_app(cfg)) as c:
        url = "/api/v1/"
        assert c.get(url + "workspace").status_code == 401
        assert c.post(url + "login").status_code == 403
        c.headers["x-guanlan"] = "1"
        assert c.post(url + "login", json={"password": "wrong"}).status_code == 401
        assert c.post(url + "login", json={"password": "test-password"}).is_success
        assert c.post(
            url + "credentials", json={"name": "test", "value": "secret-value"}
        ).is_success
        for mode in ["deep", "light"]:
            assert c.post(
                url + "pools",
                json={"name": mode, "mode": mode, "symbols": ["SH.600519"]},
            ).is_success
        c.headers["Idempotency-Key"] = "abc"
        first = c.post(url + "schedules/reference/run")
        assert (
            first.status_code == 202
            and first.json() == c.post(url + "schedules/reference/run").json()
        )
        assert jobs.run_one(cfg)
        assert c.get(url + "jobs/" + str(first.json()["id"])).json()["progress"] == 100
        state = c.get(url + "workspace")
        assert "secret-value" not in state.text
        assert state.json()["jobs"][0]["result"][0]["written"] == 1
        with cfg.db() as db:
            assert (
                Fernet(cfg.master_key.get_secret_value()).decrypt(
                    bytes(
                        db.execute("SELECT encrypted FROM provider_secret").fetchone()[
                            "encrypted"
                        ]
                    )
                )
                == b"secret-value"
            )
            j = jobs.run_schedule_now(db, "reference", "extra")
            task = jobs.claim(db)
        assert c.post(url + f"jobs/{j}/cancel").is_success
        with cfg.db() as db:
            assert not jobs.publish(db, task, 100, [])
            jobs.schedule(db)
            jobs.schedule(db)
            assert db.execute("SELECT count(*) AS n FROM job").fetchone()["n"] == 2
        c.post(url + "logout")
        assert c.get(url + "workspace").status_code == 401


def test_lease(cfg, local_plan):
    with cfg.db() as db:
        jobs.schedule(db)
        assert not jobs.claim(db)
        jobs.run_schedule_now(db, "reference", "one")
    with cfg.db() as db:
        first = jobs.claim(db)
        with cfg.db() as concurrent:
            assert jobs.claim(concurrent) is None
    with cfg.db() as db:
        db.execute("UPDATE job SET lease_until=now()-interval '1 minute'")
        second = jobs.claim(db)
        assert second["generation"] == 2
        assert not jobs.publish(db, first, 100, [])
        assert jobs.publish(db, second, 100, [])


def test_probe(cfg):
    with cfg.db() as db:
        token = service.issue(db, "probe")
    with TestClient(create_app(cfg)) as c:
        assert c.post("/mcp").status_code == 401
        c.headers.update(
            {
                "Authorization": "Bearer " + token,
                "accept": "application/json, text/event-stream",
                "host": "localhost:8000",
            }
        )
        assert c.get("/api/v1/workspace").status_code == 401
        response = c.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "get_capabilities", "arguments": {}},
            },
        )
        assert (
            response.json()["result"]["structuredContent"] == service.capabilities()
        ), response.text
        with cfg.db() as db:
            db.execute("DELETE FROM access_key")
        assert c.post("/mcp").status_code == 401

"""独立计划的认证、手动执行、时点领取与停用。"""

from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.collection import quality, quality_plan


def test_quality_schedule(cfg, monkeypatch):
    calls = []
    monkeypatch.setattr(quality, "scan", lambda settings: calls.append(settings is cfg))
    path = "monitor/schedule"
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.get(path).status_code == 401
        assert c.post("login", json={"password": "test-password"}).is_success
        assert c.get(path).json()["enabled"] is False
        quality_plan.tick(cfg)
        assert calls == []
        plan = {
            "enabled": True,
            "revision": 0,
            "schedule_type": "interval",
            "config": {"every": 30, "unit": "minutes"},
        }
        assert c.put(path, json={**plan, "config": {}}).status_code == 422
        saved = c.put(path, json=plan).json()
        due = datetime.fromisoformat(saved["next_run_at"])
        assert c.put(path, json=plan).status_code == 409
        assert c.put("plans/quality", json=plan).status_code == 404
        assert all(p["code"] != "quality" for p in c.get("plans").json())
        quality_plan.tick(cfg, due - timedelta(seconds=1))
        assert calls == []
        assert c.post("monitor/check").status_code == 202
        assert c.get(path).json() == saved
        quality_plan.tick(cfg, due)
        quality_plan.tick(cfg, due)
        assert calls == [True, True]
        disabled = c.put(path, json={**plan, "enabled": False, "revision": 1}).json()
        assert disabled["next_run_at"] is None
        quality_plan.tick(cfg, due + timedelta(days=2))
        assert calls == [True, True]

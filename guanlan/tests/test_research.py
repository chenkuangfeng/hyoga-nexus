"""隔离验证来源管理、质量和旧入口下线。"""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.collection import feeds
from guanlan.market.windows import ZONE

SYMBOL = "SH.600519"
TODAY = datetime.now(ZONE).date()
DAY = timedelta(days=1)
SAMPLE = {
    "name": "研究",
    "tier": "temporary",
    "symbols": [SYMBOL],
    "start": str(TODAY - 4 * DAY),
    "end": str(TODAY - DAY),
    "template": {"windows": {"日线": 4}, "source": "eastmoney"},
}


@pytest.fixture
def client(cfg):
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        assert c.get("research").status_code == 401
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        yield c


def test_probe_and_disable(cfg, client, monkeypatch):
    """短时复用探测状态，撤权优先于缓存。"""
    calls = []

    def fetch(*args):
        calls.append(True)
        yield {
            "security_id": SYMBOL,
            "trade_date": str(TODAY - DAY),
            "adjust": "none",
            "open": "5",
            "high": "7",
            "close": "6",
            "low": "4",
        }

    monkeypatch.setitem(feeds.ADAPTERS, "eastmoney", fetch)
    c = client
    assert c.post("research/probe/eastmoney").json()["status"] == "ok"
    assert c.post("research/probe/eastmoney").json()["cached"]
    assert len(calls) == 1
    assert c.put("research/options", json={"disabled": ["eastmoney"]}).is_success
    assert c.post("research/probe/eastmoney").status_code == 409
    assert c.post("research/demands", json=SAMPLE).status_code == 404
    assert c.post("research/snapshots", json={}).status_code == 404


def test_quality_matrix(cfg, client):
    """有授权的空市场与未配置市场明确区分，所有 P0 列真实执行聚合。"""
    import csv

    from guanlan.collection.catalog import GROUPS, SCHEMA
    from guanlan.research.quality import matrix
    from psycopg.types.json import Jsonb

    assert client.get("research/quality.csv").status_code == 200
    with cfg.db() as db:
        for code, names in GROUPS.items():
            db.execute(
                "UPDATE schedule_task SET schedule_config=%s WHERE code=%s",
                (
                    Jsonb(
                        {
                            "collection": {
                                "source": "csv",
                                "years": 1,
                                "markets": ["SH", "HK"],
                                "datasets": names.split(),
                            }
                        }
                    ),
                    code,
                ),
            )
        rows = list(matrix(db))
        assert all(r["status"] == "empty" for r in rows if r["market"] == "SH")
        assert all(r["status"] == "unconfigured" for r in rows if r["market"] == "SZ")
        assert {r["dataset"] for r in rows} == {
            d for d in SCHEMA if SCHEMA[d]["batch"] == "P0" and d != "覆盖"
        }
    rows = list(
        csv.DictReader(
            client.get("research/quality.csv").text.lstrip("\ufeff").splitlines()
        )
    )
    assert any(
        r["dataset"] == "日线" and r["field"] == "close" and r["column"] == "closing"
        for r in rows
    )


def test_offline_samples_no_network(tmp_path, monkeypatch):
    import httpx
    from guanlan.research.samples import inspect

    monkeypatch.setattr(
        httpx.HTTPTransport, "handle_request", lambda *_: pytest.fail("network")
    )
    (tmp_path / "tencent.SH.600519.json").write_bytes(b"{}")
    rows = inspect(tmp_path)["markets"]
    assert len(rows) == 4 and not any(item["ok"] for item in rows)
    assert rows[0]["error"] == "KeyError"


def test_retire_subscriptions(cfg):
    """模拟 012 已上线且有待执行任务，升级仅取消旧订阅，保留禁用策略。"""
    from alembic import command
    from alembic.config import Config

    config = Config("alembic.ini")
    command.downgrade(config, "011")
    with cfg.db() as db:
        for table in ("technical_daily", "chip_daily", "theme_rank", "theme_leader"):
            db.execute(f'DROP TABLE IF EXISTS "{table}"')
    command.upgrade(config, "012")
    with cfg.db() as db:
        db.execute("""UPDATE research_control SET options='{"disabled":["eastmoney"],"cap":10}';
            INSERT INTO job(request_key,payload,kind) VALUES
            ('legacy','{"research":{}}','collection'),('normal','{}','collection')""")
    command.upgrade(config, "head")
    with cfg.db() as db:
        assert db.execute("SELECT options FROM collection_sources").fetchone()[
            "options"
        ] == {"disabled": ["eastmoney"]}
        assert [
            r["state"] for r in db.execute("SELECT state FROM job ORDER BY id")
        ] == ["cancelled", "queued"]

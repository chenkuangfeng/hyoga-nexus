"""隔离数据库验证研究授权、实际任务、交易日事件及双时点证据。"""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from guanlan import jobs
from guanlan.api import create_app
from guanlan.collection import feeds
from guanlan.market.windows import ZONE
from guanlan.research import planner
from guanlan.research.events import active_hits
from guanlan.research.models import Options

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
    cfg.research_reserve_gb = 0
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        assert c.get("research").status_code == 401
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        yield c


def test_temporary(cfg, client, monkeypatch):
    c = client
    assert c.post("research/preview", json=SAMPLE).json()["requests"] == 1
    assert not c.get("research").json()["entries"]
    entry = c.post("research/demands", json=SAMPLE).json()["id"]
    assert c.post(f"research/demands/{entry}/extend", json={"days": 3}).is_success
    assert c.post("research/run").json()["queued"]
    assert not c.post("research/run").json()["queued"]
    calls = []

    def fetch(call, ds, market, symbols, start, end, cache):
        calls.append((start, end))
        yield {
            "security_id": SYMBOL,
            "trade_date": str(end),
            "open": "8",
            "close": "9",
            "high": "10",
            "low": "7",
            "adjust": "none",
        }

    monkeypatch.setitem(feeds.ADAPTERS, "eastmoney", fetch)
    assert jobs.run_one(cfg)
    assert calls == [(TODAY - 4 * DAY, TODAY - DAY)]
    view = c.get("research").json()
    assert view["jobs"][0]["state"] == "succeeded", view["jobs"]
    assert view["items"][0]["end"] == str(TODAY - 2 * DAY)
    q = {
        "dataset": "日线",
        "market": "SH",
        "symbol": SYMBOL,
        "start": SAMPLE["start"],
        "end": SAMPLE["end"],
        "as_of": datetime.now(ZONE).isoformat(),
        "mode": "system",
    }
    first = c.post("research/snapshots", json=q).json()
    assert first["rows"][0]["facts"]["close"] == 9
    with cfg.db() as db:
        db.execute("UPDATE research_cache SET expires_at=now()-interval '1 day'")
    assert c.get("research").json()["cache"]["protected"] == 1
    assert c.post("research/prune").json()["removed"] == 0
    with cfg.db() as db:
        assert not db.execute("SELECT 1 FROM sync_cursor").fetchone()
        assert not db.execute("SELECT 1 FROM daily_source").fetchone()
        db.execute("UPDATE daily_bar SET closing=10")
    assert c.post("research/snapshots", json=q).json()["rows"][0]["facts"]["close"] == 9
    q["as_of"] = datetime.now(ZONE).isoformat()
    assert (
        c.post("research/snapshots", json=q).json()["rows"][0]["facts"]["close"] == 10
    )
    assert c.get(f"research/snapshots/{first['id']}").json()["rows"] == first["rows"]
    q["as_of"] = str(TODAY - DAY) + "T19:00:00+08:00"
    assert not c.post("research/snapshots", json=q).json()["rows"]
    q["mode"] = "public"
    assert c.post("research/snapshots", json=q).json()["rows"][0]["facts"]["close"] == 9
    assert c.delete(f"research/demands/{entry}").is_success
    with cfg.db() as db:
        assert (
            db.execute("SELECT count(*) AS n FROM research_revision").fetchone()["n"]
            >= 2
        )
    assert c.get(f"research/snapshots/{first['id']}").status_code == 403


def test_merge_and_capacity(cfg, client, tmp_path):
    c = client
    for tier, n in [("light", 3), ("deep", 14)]:
        assert c.post(
            "research/demands",
            json={
                "name": tier,
                "tier": tier,
                "symbols": [SYMBOL],
                "template": {"windows": {"日线": n}},
            },
        ).is_success
    view = c.get("research").json()
    assert view["requests"] == 1
    assert SYMBOL in c.get("research/members.csv").text
    volume = cfg.research_volume
    cfg.research_volume = str(tmp_path / "missing")
    assert c.get("research").json()["quota"]["blocked"]
    cfg.research_volume = volume
    cfg.research_reserve_gb = 99999
    assert c.post("research/run").json()["items"][0]["blocked"] == "capacity"
    cfg.research_reserve_gb = 0
    assert len(c.post("research/run").json()["queued"]) == 1
    assert c.delete("research/demands/2").is_success
    new = c.get("research").json()
    assert new["jobs"][0]["state"] == "cancelled" and new["estimated_bytes"] == 3 * 4096
    assert not jobs.run_one(cfg)
    assert c.put(
        "research/options", json={"disabled": ["eastmoney", "baostock", "tencent"]}
    ).is_success
    assert c.get("research").json()["issues"][0][2] == "disabled"
    assert (
        c.post(
            "research/demands", json={**SAMPLE, "template": {"windows": {"日历": 1}}}
        ).status_code
        == 422
    )


def test_dynamic(cfg, client):
    with cfg.db() as db:
        job = db.execute(
            """INSERT INTO job(request_key,payload,kind) VALUES('test','{}','collection') RETURNING id"""
        ).fetchone()["id"]
        for i in range(5):
            day = TODAY - i * DAY
            db.execute(
                """INSERT INTO trade_calendar(market,business_date,identity_key,provider,job_id,calendar_date,is_open,exchange)
                VALUES('SH',%s,%s,'csv',%s,%s,%s,'SH')""",
                (day, str(i), job, day, i != 1),
            )
        for i, symbol in enumerate([SYMBOL, "SH.600520", "SH.600521"]):
            day = TODAY if i < 2 else TODAY - DAY
            db.execute(
                """INSERT INTO limit_pool(market,symbol,business_date,identity_key,provider,job_id,trade_date,pool,security_id,streak)
                 VALUES('SH',%s,%s,%s,'csv',%s,%s,'涨停',%s,2)""",
                (symbol, day, str(i), job, day, symbol),
            )
        opts = Options.model_validate(
            {
                "cap": 1,
                "rules": {
                    "连板": {"enabled": True, "lifetime": 2, "history": 2},
                    "人气": {"enabled": True},
                    "关注席位": {"enabled": True},
                    "重点题材": {"enabled": True},
                    "异动": {"enabled": True},
                },
            }
        )
        for _ in range(2):
            hits = active_hits(db, opts, TODAY, update=True)
            assert len(hits) == 2 and {h["status"] for h in hits} == {
                "active",
                "global_limit",
            }
            assert (
                next(h for h in hits if h["status"] == "active")["start"]
                == TODAY - 2 * DAY
            )
        assert planner.members(db, "test", TODAY) == []
        for i in [1, 2]:
            day = TODAY + i * DAY
            db.execute(
                """INSERT INTO trade_calendar(market,business_date,identity_key,provider,job_id,calendar_date,is_open,exchange)
                VALUES('SH',%s,%s,'csv',%s,%s,true,'SH')""",
                (day, "next" + str(i), job, day),
            )
        assert all(
            h["status"] == "expired" for h in active_hits(db, opts, TODAY + 2 * DAY)
        )


def test_probe_and_automatic(cfg, client, monkeypatch):
    """短时复用探测状态，撤权优先于缓存，临时授权不派发周期任务。"""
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
    assert c.post("research/demands", json=SAMPLE).is_success
    assert c.post(
        "research/demands",
        json={
            "name": "自动",
            "tier": "light",
            "symbols": [SYMBOL],
            "template": {
                "windows": {"日线": 2},
                "source": "tencent",
                "automatic": True,
            },
        },
    ).is_success
    with cfg.db() as db:
        planner.tick(db, cfg)
        planner.tick(db, cfg)
        jobs_in_db = db.execute(
            "SELECT payload FROM job WHERE payload ? 'research'"
        ).fetchall()
        assert (
            len(jobs_in_db) == 1 and jobs_in_db[0]["payload"]["research"]["automatic"]
        )
        assert not db.execute("SELECT 1 FROM daily_bar").fetchone()


def test_disclosure():
    """披露日晚于报告期时，按本版时刻可见，不用报告期回填。"""
    from guanlan.research.evidence import release

    row = {
        "previous": None,
        "removed": False,
        "dataset": "利润表",
        "day": TODAY - 60 * DAY,
        "observed": datetime.now(ZONE),
        "body": {"extra": {"filing_date": str(TODAY - DAY)}},
    }
    assert release(row).date() == TODAY
    row["previous"] = row["observed"] - DAY
    assert release(row) == row["observed"]
    row["body"]["extra"]["published_at"] = str(TODAY) + "T19:00:00+08:00"
    assert release(row).hour == 19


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


def test_public_and_pool_isolation(cfg, client):
    """清单不改变公共计划，已领取分片在授权失效后不能发布。"""
    from guanlan.collection import engine, query
    from guanlan.collection.catalog import resolve_targets
    from guanlan.research.models import Demand

    selection = {"source": "auto", "datasets": ["六类池", "市场汇总", "日历"]}
    assert resolve_targets(selection, []) == resolve_targets(selection, [SYMBOL])
    assert all(not symbols for _, _, symbols in resolve_targets(selection, [SYMBOL]))
    assert Demand.model_validate(
        {**SAMPLE, "symbols": ["600519.sh", "00700.HK"]}
    ).symbols == ["HK.00700", SYMBOL]
    assert (
        client.post(
            "research/demands",
            json={
                "tier": "light",
                "name": "轻养",
                "symbols": [SYMBOL],
                "template": {"windows": {"分钟": 1}},
            },
        ).status_code
        == 422
    )
    assert client.post(
        "research/demands",
        json={**SAMPLE, "symbols": [f"SH.60000{i}" for i in range(5)]},
    ).is_success
    assert len(client.post("research/run").json()["queued"]) == 5
    with cfg.db() as db:
        tasks = [jobs.claim(db) for _ in range(5)]
        assert all(tasks[:4]) and not tasks[4]
        assert planner.capacity(db, cfg)["reserved"] == 5 * 4 * 4096
        assert query.browse_scope(db, "日线", "", None, None, 1) is None
    assert client.delete("research/demands/1").is_success
    with cfg.db() as db:
        task = tasks[0]
        task["settings"] = cfg
        with pytest.raises(engine.Stopped):
            engine.guard(db, task, 50)


def test_research_cross_pool(cfg, client):
    """同一证券的不同规则共享总名额，独立事件到期，空缺按顺序重验。"""
    from guanlan.research.models import Rule
    from psycopg.types.json import Jsonb

    with cfg.db() as db:
        job = db.execute(
            "INSERT INTO job(request_key,payload,kind) VALUES('d','{}','collection') RETURNING id"
        ).fetchone()["id"]
        for i in range(3):
            day = TODAY + i * DAY
            db.execute(
                """INSERT INTO trade_calendar(market,business_date,identity_key,provider,job_id,calendar_date,is_open,exchange)
                VALUES('SH',%s,%s,'csv',%s,%s,true,'SH')""",
                (day, str(i), job, day),
            )
        for name, symbol, lifetime in [
            ("人气", SYMBOL, 1),
            ("连板", SYMBOL, 2),
            ("连板", "SH.600520", 3),
        ]:
            db.execute(
                "INSERT INTO research_hit(rule,symbol,day,settings) VALUES(%s,%s,%s,%s)",
                (
                    name,
                    symbol,
                    TODAY,
                    Jsonb(Rule(lifetime=lifetime, history=1).model_dump()),
                ),
            )
        opts = Options.model_validate(
            {
                "cap": 1,
                "rules": {
                    "连板": {"enabled": True},
                    "人气": {"enabled": True, "priority": 30},
                },
            }
        )
        for i, expected in enumerate([[SYMBOL, SYMBOL], [SYMBOL], ["SH.600520"]]):
            assert [
                h["symbol"]
                for h in active_hits(db, opts, TODAY + i * DAY, update=True)
                if h["status"] == "active"
            ] == expected


def test_member_scope(cfg, client):
    """只展开当前有效的成分，失效日当天不再纳入。"""
    with cfg.db() as db:
        job = db.execute(
            "INSERT INTO job(request_key,payload,kind) VALUES('m','{}','collection') RETURNING id"
        ).fetchone()["id"]
        for i, until in enumerate((None, TODAY)):
            db.execute(
                """INSERT INTO board_member_history(market,symbol,business_date,identity_key,provider,job_id,
                group_id,security_id,valid_from,valid_to)
                VALUES('SH',%s,%s,%s,'csv',%s,'A',%s,%s,%s)""",
                (
                    f"SH.60000{i}",
                    TODAY - DAY,
                    str(i),
                    job,
                    f"SH.60000{i}",
                    TODAY - DAY,
                    until,
                ),
            )
    spec = {
        "tier": "deep",
        "group": "A",
        "name": "成分",
        "template": {"windows": {"日线": 1}},
    }
    assert client.post("research/demands", json=spec).is_success
    view = client.get("research").json()
    assert [item["symbol"] for item in view["items"]] == ["SH.600000"]
    assert "SH.600001" not in client.get("research/members.csv").text


def test_cache_prune_and_market_cap(cfg, client):
    """默认跨池上限和过期无引用缓存回收互不影响事实。"""
    from guanlan.research.models import Rule
    from psycopg.types.json import Jsonb

    with cfg.db() as db:
        job = db.execute(
            "INSERT INTO job(request_key,payload,kind) VALUES('capacity','{}','collection') RETURNING id"
        ).fetchone()["id"]
        db.execute(
            """INSERT INTO trade_calendar(market,business_date,identity_key,provider,job_id,calendar_date,is_open,exchange)
               VALUES('SH',%s,'day','csv',%s,%s,true,'SH')""",
            (TODAY, job, TODAY),
        )
        db.execute(
            """INSERT INTO research_cache VALUES(%s,'example',%s,%s,now()-interval '1 second')""",
            (job, TODAY, TODAY),
        )
        rule = Rule(enabled=True, history=1, limit=300)
        db.execute(
            """INSERT INTO research_hit(rule,symbol,day,settings)
           SELECT CASE WHEN i=300 THEN '人气' ELSE '连板' END,'SH.'||(600000+i)::text,%s,%s
           FROM generate_series(0,300) i""",
            (TODAY, Jsonb(rule.model_dump())),
        )
        options = Options(rules={"连板": rule, "人气": rule})
        hits = active_hits(db, options, TODAY, update=True)
        assert len([h for h in hits if h["status"] == "active"]) == 300
        assert len([h for h in hits if h["status"] == "global_limit"]) == 1
    assert client.post("research/prune").json()["removed"] == 1
    with cfg.db() as db:
        assert db.execute("SELECT 1 FROM trade_calendar").fetchone()
        assert (
            db.execute("SELECT count(*) AS n FROM research_hit").fetchone()["n"] == 301
        )


def test_historical_snapshot_rejection(cfg, client):
    data = {
        "symbol": SYMBOL,
        "dataset": "行情快照",
        "market": "SH",
        "start": SAMPLE["start"],
        "end": SAMPLE["end"],
        "mode": "public",
        "as_of": str(TODAY - DAY) + "T22:00:00+08:00",
    }
    assert (
        client.post("research/snapshots", json=data).json()["detail"]
        == "no_historical_snapshot"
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

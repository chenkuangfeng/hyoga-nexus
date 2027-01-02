"""进度迁移与名录刷新使用本地假数据，禁止调用市场接口。"""

from datetime import datetime, timedelta

from alembic import command
from alembic.config import Config
from guanlan import jobs, schedules
from guanlan.collection import cursors, engine
from guanlan.collection.catalog import OWNER, Selection
from guanlan.collection.tet import Fetcher
from guanlan.market.windows import ZONE

NOW = datetime(2026, 6, 10, 19, tzinfo=ZONE)


def test_merge(cfg):
    config = Config("alembic.ini")
    command.downgrade(config, "057")
    with cfg.db() as db:
        db.execute("""
            INSERT INTO sync_cursor(dataset,market,symbol,earliest_date,latest_date)
            VALUES ('日线','SH','SH.600001','2026-01-01','2026-01-31');
            INSERT INTO stock_collection_cursor(dataset,symbol,provider,earliest_date,latest_date)
            VALUES ('日线','SH.600001','tencent','2026-01-05','2026-01-30')
        """)
    command.upgrade(config, "head")
    with cfg.db() as db:
        assert not db.execute("SELECT to_regclass('sync_cursor') AS old").fetchone()[
            "old"
        ]
        assert not db.execute(
            "SELECT to_regclass('stock_collection_cursor') AS old"
        ).fetchone()["old"]
        (row,) = db.execute("SELECT * FROM collection_cursor")
        assert row["checked_from"].day == 1 and row["checked_until"].day == 31
        assert row["earliest_date"].day == 5 and row["latest_date"].day == 30


def test_daily_master(cfg, monkeypatch):
    assert set(cursors.POLICY) == set(OWNER)
    calls = []

    def fetch(q, *_):
        calls.append(q.market)
        yield {
            "security_id": "SH.600001" if q.market == "SH" else "SZ.000001",
            "valid_from": str(q.end),
            "name": "示例",
        }

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    with cfg.db() as db:
        schedules.update_task(
            db,
            "reference",
            collection=Selection(
                source="baostock", markets=["SH"], datasets=["证券"], years=1
            ),
        )

    def run(key, now=NOW, operation="history"):
        with cfg.db() as db:
            ident = engine.enqueue(
                db, "reference", key, "manual", now=now, operation=operation
            )
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            job = db.execute("SELECT * FROM job WHERE id=%s", (ident,)).fetchone()
            assert job["state"] == "succeeded", job["result"]
            return job["dataset_progress"][0]

    first = run("first")
    assert first["written"] == first["inserted"] == first["received"] == 2
    assert first["updated"] == 0
    assert run("repeat")["skipped"] == 2 and calls == ["SH", "SZ"]
    assert run("force", operation="force")["written"] == 0
    assert run("tomorrow", NOW + timedelta(days=1))["written"] == 2
    assert calls == ["SH", "SZ"] * 3


def test_calendar_quality(cfg):
    """普通计划复用边界，独立检查从日历事实识别中间断档。"""
    from guanlan.collection import calendars, source_audit, source_snapshot

    day = NOW.date()
    first = day - timedelta(days=2)
    with cfg.db() as db:
        db.execute("""INSERT INTO job(kind,request_key,payload,state)
                   VALUES ('collection','test','{}','succeeded')""")
        db.execute(
            """INSERT INTO trade_calendar
                   (market,business_date,provider,identity_key,job_id,calendar_date,is_open)
                   SELECT 'SH',d,'baostock',d::text,1,d,true FROM unnest(%s::date[]) AS d""",
            ([first, day],),
        )
        cursors.refreshed(
            db,
            "日历",
            "SH",
            [""],
            "baostock",
            first,
            day,
            [{"d": str(first)}, {"d": str(day)}],
        )
        assert not calendars.windows(db, "SH", "baostock", first, day)
        assert not db.execute("SELECT 1 FROM source_quality_snapshot").fetchone()
        source_snapshot.scan(db, lambda: None)
        row = next(
            r
            for r in source_audit.report(db)
            if r["dataset"] == "日历"
            and r["market"] == "SH"
            and r["provider"] == "baostock"
        )
        assert row["check"] == "进度异常" and "日历缺 1 天" in row["progress_issue"]


def test_refresh_interval(cfg):
    """短周期只适用于授权的整份接口，冻结到任务，过期后重新获取。"""
    from guanlan.collection import plans

    ds = "M2同比"
    with cfg.db() as db:
        schedules.update_task(
            db, "macro", collection=Selection(source="auto", years=1, datasets=[ds])
        )
    from fastapi.testclient import TestClient
    from guanlan.api import create_app

    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as browser:
        browser.headers["X-Guanlan"] = "1"
        assert browser.post("login", json={"password": "test-password"}).is_success
        clock = next(
            row for row in browser.get("plans").json() if row["code"] == "other"
        )
        data = {
            key: clock[key]
            for key in ("revision", "enabled", "config", "schedule_type")
        }
        for invalid in ({"证券": 5}, {ds: 1440}):
            assert (
                browser.put(
                    "plans/other", json={**data, "refresh_minutes": invalid}
                ).status_code
                == 422
            )
        assert browser.put(
            "plans/other", json={**data, "refresh_minutes": {ds: 15}}
        ).is_success
    day = NOW.date()
    with cfg.db() as db:
        (job,) = plans.dispatch(db, "other", "short", NOW, manual=True)
        payload = db.execute("SELECT payload FROM job WHERE id=%s", (job,)).fetchone()[
            "payload"
        ]
        assert payload["refresh_minutes"] == 15
        cursors.refreshed(db, ds, "SH", [""], "akshare", day, day, [{"d": day}])
        args = db, ds, "SH", [""], "akshare", day, day
        assert cursors.fresh(*args, 15)
        db.execute(
            "UPDATE collection_cursor SET last_synced_at=clock_timestamp()-interval '16 minutes'"
        )
        assert not cursors.fresh(*args, 15)
        assert cursors.fresh(*args)

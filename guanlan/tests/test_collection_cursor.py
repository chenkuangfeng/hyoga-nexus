"""进度迁移与名录刷新使用本地假数据，禁止调用市场接口。"""

from plan_data import configure
from datetime import datetime, timedelta

from alembic import command
from alembic.config import Config
from guanlan import jobs
from guanlan.collection import cursors, engine
from guanlan.collection.catalog import PRIMARY_PLAN, Selection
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
    assert set(cursors.POLICY) == set(PRIMARY_PLAN)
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
        configure(db, collection=Selection(
                source="baostock", markets=["SH"], datasets=["证券"], years=1
            ),
        )

    def run(key, now=NOW, operation="history"):
        with cfg.db() as db:
            ident = engine.enqueue(db, "base/证券", key, "manual", now=now, operation=operation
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
    assert run("tomorrow", NOW + timedelta(days=1))["written"] == 0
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
        configure(db, collection=Selection(source="auto", years=1, datasets=[ds])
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


def test_low_frequency(cfg, monkeypatch):
    """跨日复用逐股检查，新增股票优先，到期保留修订重叠窗口。"""
    from guanlan.collection import plans, public

    calls = []
    a, b = "SH.600001", "SH.600002"

    def fetch(q, *_):
        symbol = q.symbols[0]
        calls.append((q.dataset, symbol, q.start, q.end))
        if q.dataset == "股本":
            yield {
                "security_id": symbol,
                "effective_date": str(q.end),
                "total_shares": 100,
                "tradable_shares": 60,
            }
        else:
            yield public.map_row(
                q.dataset,
                symbol,
                q.end,
                {"涉及概念": "示例","概念映射":[{"name":"示例","code":"300001"}], "一级行业": "制造", "二级行业": "机械"},
            )

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    for ds, days in (("股本", 7), ("行业成员", 30), ("概念成员", 7)):

        def run(n, symbols):
            calls.clear()
            with cfg.db() as db:
                configure(
                    db,
                    collection=Selection(
                        source="eastmoney" if ds == "股本" else "ths",
                        datasets=[ds],
                        symbols=symbols,
                        years=5,
                    ),
                )
                ids = plans.dispatch(
                    db,
                    "base",
                    f"{ds}-{n}",
                    NOW + timedelta(days=n),
                    manual=True,
                    special=[ds],
                )
            assert len(ids) == 1
            assert jobs.run_one(cfg)
            with cfg.db() as db:
                job = db.execute(
                    "SELECT state,result FROM job WHERE id=%s", (ids[0],)
                ).fetchone()
                assert job["state"] == "succeeded", job["result"]

        run(0, [a])
        assert len(calls) == 1
        run(1, [a])
        assert not calls
        run(days, [a, b])
        assert [c[1] for c in calls] == [b, a]
        if ds == "股本":
            assert calls[-1][2] == NOW.date() - timedelta(days=29)


def test_checked_empty(cfg, monkeypatch):
    """空窗口经东财明确确认才推进，实际股本日期不变。"""
    from guanlan.collection import plans
    import httpx

    calls = []

    def request(self, method, url, **kwargs):
        calls.append(url)
        return httpx.Response(
            200, json={"code": 9201, "result": None}, request=httpx.Request(method, url)
        )

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    with cfg.db() as db:
        configure(
            db,
            collection=Selection(
                source="eastmoney", datasets=["股本"], symbols=["SH.600001"], years=5
            ),
        )
    for n in (0, 1):
        with cfg.db() as db:
            assert plans.dispatch(
                db, "base", str(n), NOW + timedelta(days=n), manual=True
            )
        assert jobs.run_one(cfg)
    with cfg.db() as db:
        row = db.execute(
            "SELECT * FROM collection_cursor WHERE dataset='股本'"
        ).fetchone()
        assert row and row["last_refresh_date"] == row["checked_until"] == NOW.date()
        assert row["latest_date"] is None and len(calls) == 1


def test_stock_refresh_config(cfg):
    """计划配置以分钟保存整天数，零回看与使用默认值可区分。"""
    from fastapi.testclient import TestClient
    from guanlan.api import create_app
    from guanlan.collection import plans

    ds = "股本"
    with cfg.db() as db:
        configure(
            db,
            collection=Selection(
                source="eastmoney", datasets=[ds], years=5, symbols=["SH.600001"]
            ),
        )
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as browser:
        browser.headers["X-Guanlan"] = "1"
        assert browser.post("login", json={"password": "test-password"}).is_success
        clock = next(
            row for row in browser.get("plans").json() if row["code"] == "base"
        )
        assert clock["default_days"]["行业成员"] == 30
        assert clock["default_days"]["概念成员"] == clock["default_days"][ds] == 7
        assert clock["default_revisions"][ds] == 30
        data = {k: clock[k] for k in ("revision", "enabled", "config", "schedule_type")}
        for invalid in (0, 15, 1441, 367 * 1440):
            assert (
                browser.put(
                    "plans/base", json={**data, "refresh_minutes": {ds: invalid}}
                ).status_code
                == 422
            )
        assert browser.put(
            "plans/base",
            json={**data, "refresh_minutes": {ds: 2 * 1440}, "revisions": {ds: 0}},
        ).is_success
    with cfg.db() as db:
        (job,) = plans.dispatch(db, "base", "custom", NOW, manual=True)
        payload = db.execute("SELECT payload FROM job WHERE id=%s", (job,)).fetchone()[
            "payload"
        ]
        assert payload["refresh_minutes"] == 2880 and payload["revisions"] == {}
        args = db, ds, "SH", ["SH.600001"], "eastmoney"
        day = NOW.date()
        cursors.checked_empty(*args, day - timedelta(days=365), day)
        assert cursors.fresh(*args, day, day + timedelta(days=1), 2880)
        assert not cursors.fresh(*args, day, day + timedelta(days=2), 2880)
        assert not cursors.fresh(*args, day - timedelta(days=366), day, 2880)

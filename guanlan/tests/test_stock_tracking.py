"""新跟踪表、批量接口、独立派发与选股范围回归。"""

import json
from datetime import timedelta

import httpx
import pytest
from fastapi import HTTPException
from guanlan import jobs, schedules, stock_tracking, watchlist
from guanlan.collection import engine, plans, selected_stocks, tushare
from guanlan.collection.catalog import Selection
from guanlan.collection.progress import DatasetProgress
from test_closing import DAY, NOW, prepare
from test_tushare import configure

S = "SH.600001"


def test_tracking(cfg):
    with cfg.db() as db:
        stock_tracking.record(
            db, "日线", "csv", [(S, DAY), (S, DAY - timedelta(days=2))]
        )
        assert (
            stock_tracking.windows(
                db, "日线", S, DAY - timedelta(days=2), DAY, single=True
            )
            == []
        )
        assert stock_tracking.windows(
            db, "日线", S, DAY - timedelta(days=3), DAY + timedelta(days=1), single=True
        ) == [
            (DAY - timedelta(days=3), DAY - timedelta(days=3)),
            (DAY + timedelta(days=1), DAY + timedelta(days=1)),
        ]
        assert stock_tracking.bounds(db, "复权因子", [S]) == {}
    with pytest.raises(RuntimeError), cfg.db() as db:
        stock_tracking.record(db, "日线", "csv", [(S, DAY + timedelta(days=1))])
        raise RuntimeError
    with cfg.db() as db:
        assert stock_tracking.bounds(db, "日线", [S])[S][1] == DAY


def test_independent_workers(cfg):
    assert cfg.worker_concurrency == 3
    with cfg.db() as db:
        prepare(db, "auto", ["日线", "估值", "资金分档"])
        ids = plans.dispatch(db, "close", "one", NOW, manual=True)
        assert len(ids) == 3
        claimed = [jobs.claim(db) for _ in ids]
        assert {r["id"] for r in claimed} == set(ids)
        assert jobs.claim(db) is None
        assert plans.dispatch(db, "close", "dup", NOW, special=["估值"]) is None
        db.execute("UPDATE job SET state='cancelled' WHERE id=%s", (ids[1],))
        assert len(plans.dispatch(db, "close", "again", NOW, special=["估值"])) == 1
        assert (
            db.execute("SELECT count(*) n FROM job WHERE state='running'").fetchone()[
                "n"
            ]
            == 2
        )
        assert (
            len(
                {
                    j["batch_id"]
                    for j in plans.recent_jobs(db, "close")
                    if j["id"] in ids
                }
            )
            == 1
        )


def test_other_plan_same_owner(cfg):
    with cfg.db() as db:
        watchlist.add_items(db, watchlist.WatchlistAddRequest(symbols=[S]))
        schedules.update_task(
            db,
            "reports",
            collection=Selection(source="auto", datasets=["估值"], years=2),
        )
        assert plans.dispatch(db, "close", "value", NOW)
        task = jobs.claim(db)
        change = plans.Change(
            revision=0,
            rate=45,
            enabled=False,
            schedule_type="daily",
            config={"time": "16:00"},
            parts={"reports": Selection(source="auto", datasets=["利润表"], years=3)},
        )
        plans.apply_parts(db, "finance", change)
        assert (
            db.execute(
                "SELECT schedule_config FROM schedule_task WHERE code='reports'"
            ).fetchone()["schedule_config"]["requests_per_minute"]
            == 45
        )
        engine.guard(db, task, 10)


def test_selected(cfg):
    with cfg.db() as db:
        watchlist.add_items(db, watchlist.WatchlistAddRequest(symbols=[S]))
        req = selected_stocks.StockBatch(origin="watch", symbols=[S, S])
        ids = selected_stocks.enqueue(db, req, "key")
        assert selected_stocks.enqueue(db, req, "key") == ids
        rows = plans.recent_jobs(db)
        assert {"日线", "估值", "技术指标"} <= {r["unit_dataset"] for r in rows}
        assert all(r["selected_origin"] == "watch" for r in rows)
        for row in db.execute("SELECT payload FROM job WHERE id=ANY(%s)", (ids,)):
            assert row["payload"]["selection"]["symbols"] == [S]
        with pytest.raises(HTTPException):
            selected_stocks.enqueue(
                db, selected_stocks.StockBatch(origin="dragon", symbols=[S]), "no"
            )


def test_dragon_selection(cfg):
    from test_dragon import seed

    with cfg.db() as db:
        seed(db, DAY)
        req = selected_stocks.StockBatch(origin="dragon", symbols=[S], dataset="日线")
        assert len(selected_stocks.enqueue(db, req, "dragon")) == 1
        assert not db.execute(
            "SELECT 1 FROM watchlist_item WHERE symbol=%s", (S,)
        ).fetchone()
        task = jobs.claim(db)
        engine.guard(db, task, 10)


def test_safe_log():
    tracker = DatasetProgress([("日线", "SH", [S], S)])
    tracker.begin(0, {"symbol": S, "attempts": []})
    for i in range(12):
        tracker.request("tushare_pro", {"token": "hidden", "trade_date": str(i)})
    messages = tracker.snapshot(None)[0]["messages"]
    assert len(messages) == 10 and "hidden" not in json.dumps(messages)
    assert messages[0]["params"]["trade_date"] == "2"


def test_moneyflow():
    row = tushare._stock(
        "资金分档",
        S,
        dict(
            trade_date="20260108",
            **{
                f"{side}_{group}_amount": n
                for side, n in (("buy", 3), ("sell", 1))
                for group in ("sm", "md", "lg", "elg")
            },
        ),
        DAY,
    )
    assert len(row) == 5 and row[-1]["net"] == "40000"
    assert all(engine.normalize("资金分档", "SH", r) for r in row)


def test_metric_dates(cfg, monkeypatch):
    configure(cfg)
    calls = []

    def request(self, method, url, **kw):
        body = kw["json"]
        assert body["api_name"] == "daily_basic"
        day = body["params"]["trade_date"]
        calls.append(day)
        return httpx.Response(
            200,
            request=httpx.Request(method, url),
            json={
                "code": 0,
                "data": {
                    "fields": body["fields"].split(","),
                    "items": [
                        [f"60000{i}.SH", day, 23, 1, 5, 2, 100, 80] for i in range(1, 4)
                    ],
                },
            },
        )

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    monkeypatch.setattr(engine.daily_history, "MINIMUM", 2)
    monkeypatch.setattr(engine, "reserve", lambda *_: True)
    with cfg.db() as db:
        prepare(db, "auto", ["日线", "估值"])
        db.execute("""INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
            VALUES ('SH','2026-01-07','2026-01-07','csv','prior',1,true)""")
    for key in ("first", "second"):
        with cfg.db() as db:
            (jid,) = plans.dispatch(
                db, "close", key, NOW, manual=True, special=["估值"]
            )
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            job = db.execute("SELECT * FROM job WHERE id=%s", (jid,)).fetchone()
            assert job["state"] == "succeeded", job["result"]
            if key == "first":
                assert sum(r["written"] for r in job["result"]) == 6
                assert job["dataset_progress"][0]["messages"]
    assert calls == ["20260107", "20260108"]


def test_selected_daily(cfg, monkeypatch):
    configure(cfg)
    calls = []

    def request(self, method, url, **kw):
        body = kw["json"]
        calls.append(body["params"])
        day = body["params"]["end_date"]
        return httpx.Response(
            200,
            request=httpx.Request(method, url),
            json={
                "code": 0,
                "data": {
                    "fields": body["fields"].split(","),
                    "items": [["600001.SH", day, 10, 13, 9, 12, 20, 45, 10, 20]],
                },
            },
        )

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    monkeypatch.setattr(engine, "reserve", lambda *_: True)
    with cfg.db() as db:
        watchlist.add_items(db, watchlist.WatchlistAddRequest(symbols=[S, "SH.600002"]))
        for symbol in [S, "SH.600002"]:
            req = selected_stocks.StockBatch(
                origin="watch", symbols=[symbol], dataset="日线"
            )
            selected_stocks.enqueue(db, req, symbol)
        with db.transaction(force_rollback=True):
            assert jobs.claim(db) and jobs.claim(db)
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        row = db.execute(
            "SELECT state,error,result FROM job WHERE payload ? 'selected_members' ORDER BY id LIMIT 1"
        ).fetchone()
        assert row["state"] == "succeeded", (row, calls)
        assert S in stock_tracking.bounds(db, "日线", [S]), (row, calls)
        prior = db.execute(
            "SELECT id FROM job WHERE state='succeeded' AND payload ? 'selected_members'"
        ).fetchone()
        (new_id,) = selected_stocks.restart(db, prior["id"], "again")
        payload = db.execute(
            "SELECT payload FROM job WHERE id=%s", (new_id,)
        ).fetchone()["payload"]
        assert payload["selection"]["symbols"] == [S]
        assert payload["unit_dataset"] == "日线"

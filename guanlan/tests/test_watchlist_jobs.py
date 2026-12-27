"""自选与计划共用执行器，使用隔离数据库与离线来源。"""

from datetime import datetime

import httpx
import pytest
from guanlan import jobs, schedules, watchlist
from guanlan.collection import engine
from guanlan.collection.catalog import Selection
from guanlan.collection.tet import Fetcher
from guanlan.market.windows import ZONE, start_date

STOCK = "SH.600001"


def test_watchlist_quote_batches(cfg, monkeypatch):
    """51 只只发两批，重试仍领取时隙。第一批缺项不影响后一批。"""
    symbols = [f"SH.{600001 + i}" for i in range(51)]
    calls, slots = [], []

    def request(self, method, url, **kw):
        keys = url.split("q=")[1].split(",")
        calls.append(keys)
        assert self.retries == 1 and self.delay == 3
        if len(calls) == 1:
            return httpx.Response(503, request=httpx.Request(method, url))
        lines = []
        for key in keys:
            if key == "sh600002":
                continue
            fields = [""] * 50
            fields[1:7] = ["样本", key[2:], "10", "10", "10", "100"]
            fields[30] = datetime.now(ZONE).strftime("%Y%m%d%H%M%S")
            fields[33:35] = ["11", "9"]
            lines.append(f'v_{key}="{"~".join(fields)}";')
        return httpx.Response(200, request=httpx.Request(method, url),
                              content="\n".join(lines).encode("gb18030"))

    monkeypatch.setattr(httpx.Client, "request", request)
    monkeypatch.setattr(engine, "reserve", lambda db, source, rate: not slots.append((source, rate)))
    monkeypatch.setattr(engine.time, "sleep", lambda _: None)
    with cfg.db() as db:
        watchlist.add_items(db, watchlist.WatchlistAddRequest(symbols=symbols))
        schedules.update_task(db, "realtime", requests_per_minute=24, collection=Selection(
            source="tencent", datasets=["行情快照"], years=1, retries=1, retry_delay=3,
        ))
        jid = engine.enqueue_quotes(db, None, "batch")["job_id"]
        assert engine.enqueue_quotes(db, symbols, "repeat") == {"job_id": jid, "reused": True}
    assert jobs.run_one(cfg)
    assert list(map(len, calls)) == [50, 50, 1] and calls[0] == calls[1]
    assert slots == [("tencent", 24)] * 3
    with cfg.db() as db:
        job = db.execute("SELECT * FROM job WHERE id=%s", (jid,)).fetchone()
        assert job["state"] == "partial", job["result"]
        assert job["result"][0]["failed"] == ["SH.600002"]
        assert job["dataset_progress"][0]["failed"] == 1
        assert db.execute("SELECT count(*) n FROM quote_snapshot").fetchone()["n"] == 50


@pytest.mark.parametrize("action", ["remove", "cancel"])
def test_quote_guard(cfg, monkeypatch, action):
    """授权在请求期间失效，不能写入回包。"""
    with cfg.db() as db:
        watchlist.add_items(db, watchlist.WatchlistAddRequest(symbols=[STOCK]))
        jid = engine.enqueue_quotes(db, None, "guard")["job_id"]

    def fetch(q, call, *args):
        call(None)
        with cfg.db() as db:
            if action == "remove":
                watchlist.remove_item(db, STOCK)
                watchlist.add_items(db, watchlist.WatchlistAddRequest(symbols=[STOCK]))
            else:
                db.execute("UPDATE job SET state='cancelled' WHERE id=%s", (jid,))
        yield {"security_id": STOCK, "quote_at": datetime.now(ZONE).isoformat(), "last": 10}

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        job = db.execute("SELECT state,result FROM job WHERE id=%s", (jid,)).fetchone()
        assert job["state"] == ("cancelled" if action == "cancel" else "failed")
        if action == "remove":
            assert job["result"][0]["error"] == "scope_changed"
        assert not db.execute("SELECT 1 FROM quote_snapshot").fetchone()


def test_stock_plan_resume(cfg, monkeypatch):
    """两个来源使用不同窗口和频率，中途取消后保留前一组提交，强刷不读断点。"""
    seen, slots = [], []
    with cfg.db() as db:
        watchlist.add_items(db, watchlist.WatchlistAddRequest(symbols=[STOCK]))
        schedules.update_task(db, "reference", requests_per_minute=23, collection=Selection(
            source="baostock", datasets=["交易状态"], years=2, retries=0, retry_delay=1,
        ))
        schedules.update_task(db, "prices", requests_per_minute=48, collection=Selection(
            source="eastmoney", datasets=["日线"], years=4, retries=2, retry_delay=4,
        ))

    def fetch(q, call, *args):
        call(None)
        seen.append((q.provider, q.start, q.end))
        if q.dataset == "交易状态":
            yield {"security_id": STOCK, "trade_date": str(q.end), "suspended": False, "risk_tag": "0"}
        else:
            if len(seen) == 2:
                with cfg.db() as db:
                    db.execute("UPDATE job SET state='cancelled' WHERE request_key='pause'")
            yield {"security_id": STOCK, "trade_date": str(q.end), "open": 10, "low": 9,
                   "high": 12, "close": 11, "adjust": "none", "volume": 100}

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    monkeypatch.setattr(engine, "reserve", lambda db, source, rate: not slots.append((source, rate)))
    for key in ("pause", "resume", "force"):
        with cfg.db() as db:
            jid = engine.enqueue_stock(db, STOCK, key, {"prices", "reference"}, force=key == "force")["job_id"]
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            job = db.execute("SELECT * FROM job WHERE id=%s", (jid,)).fetchone()
            assert job["state"] == ("cancelled" if key == "pause" else "succeeded"), job["result"]
            if key == "resume":
                assert job["result"][0]["skipped"] == "committed"
                assert not db.execute("SELECT 1 FROM collection_checkpoint WHERE symbol=%s", (STOCK,)).fetchone()
    assert slots == [("baostock", 23), ("eastmoney", 48), ("eastmoney", 48),
                     ("baostock", 23), ("eastmoney", 48)]
    for provider, first, last in seen:
        assert first == start_date(last, 2 if provider == "baostock" else 4)


def test_minute_policy_conflict_and_recheck(cfg):
    """分钟同时属于两个组，优先主组。冻结后调整限速会阻断出站和在途复用。"""
    with cfg.db() as db:
        watchlist.add_items(db, watchlist.WatchlistAddRequest(symbols=[STOCK]))
        for code, source, years in (("realtime", "auto", 1), ("prices", "sina", 2)):
            schedules.update_task(db, code, requests_per_minute=30, collection=Selection(
                source=source, datasets=["分钟"], years=years, retries=2, retry_delay=5,
            ))
        engine.enqueue_stock(db, STOCK, "new", {"prices", "realtime"})
    with cfg.db() as db:
        task = jobs.claim(db)
        assert task["payload"]["stock_policies"] == {"分钟": {
            "group": "prices", "source": "sina", "years": 2, "rate": 30, "retries": 2, "retry_delay": 5,
        }}
        engine.guard(db, task, 15)
    with cfg.db() as db:
        schedules.update_task(db, "prices", requests_per_minute=15)
        with pytest.raises(engine.StockSyncConflict):
            engine.enqueue_stock(db, STOCK, "changed", {"prices", "realtime"})
        with pytest.raises(engine.Stopped):
            engine.guard(db, task, 20)

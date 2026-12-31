"""离线覆盖诊断、恢复授权、故障隔离、空间与过期日志。"""

from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from guanlan import jobs, schedules
from guanlan.api import create_app
from guanlan.collection import engine, feeds, reliability
from guanlan.collection.catalog import Selection
from guanlan.collection.tet import Fetcher
from guanlan.market.windows import ZONE


def test_backoff(monkeypatch):
    now = 0
    monkeypatch.setattr(reliability, "monotonic", lambda: now)
    state = reliability.Backoff()
    key = ("akshare", "盘口快照")
    for rate in (30, 15, 7):
        state.record(*key, "network_error")
        assert state.rate(*key, 60) == rate
    assert state.blocked(*key)
    assert not state.blocked("akshare", "深市ETF份额")
    now = 61
    assert not state.blocked(*key)
    state.record(*key, "no_data")
    assert state.rate(*key, 60) == 60


def test_sina_quotes_and_daily():
    day = datetime.now(ZONE).date()
    fields = (
        ["样本", "10", "9", "12", "13", "8", "", "", "100", "1100"]
        + [""] * 20
        + [str(day), "15:01:00"]
    )
    body = f'var hq_str_sh600519="{",".join(fields)}";'.encode("gb18030")

    def call(url, **kwargs):
        return httpx.Response(200, content=body)

    args = ("SH", ["SH.600519"], day, day, {})
    row = next(feeds.sina(call, "行情快照", *args))
    assert row["cum_volume"] == "100" and row["quote_at"].endswith("15:01:00+08:00")
    with pytest.raises(ValueError, match="identity"):
        list(feeds.sina(call, "行情快照", "SH", ["SH.600001"], day, day, {}))
    body = (
        '=([{"day":"'
        + str(day)
        + '","open":"10","high":"13","low":"8","close":"12","volume":"100"}]);'
    ).encode()
    fact = next(feeds.sina(call, "日线", *args))
    assert engine.normalize("日线", "SH", fact)[3]["volume"] == "100"


@pytest.mark.parametrize("unified", [False, True, "metric"])
def test_recovery(cfg, monkeypatch, unified):
    """同一市场只重试失败证券，拒绝陈旧基次、越界数据集和重复派发。"""
    path = "schedules/realtime"
    today = datetime.now(ZONE).date()
    calls = []

    def fetch(q, *args):
        calls.append(q.symbols)
        if q.symbols[0].endswith("519") and len(calls) <= 2:
            raise ConnectionError
        yield {
            "股票代码": q.symbols[0][3:],
            "security_id": q.symbols[0],
            "subject": q.symbols[0],
            "trade_date": str(today),
            "record_id": q.symbols[0],
        }

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    with cfg.db() as db:
        schedules.update_task(
            db,
            "realtime",
            collection=Selection(
                source="akshare",
                datasets=["盘口快照"],
                markets=["SH"],
                symbols=["SH.600519", "SH.600010"],
                years=1,
            ),
        )
        jid = jobs.run_schedule_now(db, "realtime", "first")
    assert jobs.run_one(cfg)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        assert c.get(path + "/diagnostics").status_code == 401
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        report = c.get(path + "/diagnostics").json()
        assert report["retryable"] and report["rows"][0]["failed"] == 1, report
        assert report["rows"][0]["last_success"]

        def post(query, key):
            return c.post(path + "/run?" + query, headers={"Idempotency-Key": key})

        query = f"retry_from={jid}"
        assert post("fill=日线", "bad").status_code == 409
        if unified:
            diagnosis = "plans/live/diagnostics"
            snapshot = c.get(diagnosis).json()["snapshot"]
            url = diagnosis + "?retry=true"
            if unified == "metric":
                url += "&retry_dataset=盘口快照&retry_job="
                assert c.post(url + str(jid+1), headers={"Idempotency-Key":"stale"}, json=snapshot).status_code == 409
                url += str(jid)
            response = c.post(url, headers={"Idempotency-Key":"retry"},json=snapshot)
        else:
            response = post(query, "retry")
            assert post(query, "retry").json() == response.json()
        assert response.status_code == 202, response.text
        assert jobs.run_one(cfg)
        assert len(calls) == 3 and calls[-1] == ("SH.600519",)
        assert post(query, "changed").status_code == 409
        assert post("fill=盘口快照", "fill").status_code == 202
        assert jobs.run_one(cfg)
        assert len(calls) == 5
        assert c.get(path + "/diagnostics").json()["rows"][0]["received"] == 2


def test_capacity_and_history(cfg, local_plan, monkeypatch):
    """空间不足不出站，明细过期保留任务身份。"""
    with cfg.db() as db:
        first = jobs.run_schedule_now(db, "reference", "first")
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        db.execute(
            "UPDATE job SET finished_at=now()-interval '100 days' WHERE id=%s", (first,)
        )
        reliability.compact(db, cfg.job_detail_days)
        assert db.execute("SELECT result FROM job WHERE id=%s", (first,)).fetchone()[
            "result"
        ] is None
        second = jobs.run_schedule_now(db, "reference", "second")
    monkeypatch.setattr(reliability, "has_space", lambda cfg: False)
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        assert db.execute(
            "SELECT state,error FROM job WHERE id=%s", (second,)
        ).fetchone() == {"state": "failed", "error": "capacity"}
        reliability.compact(db, cfg.job_detail_days)
        assert (
            db.execute("SELECT result FROM job WHERE id=%s", (first,)).fetchone()[
                "result"
            ]
            is None
        )
        assert (
            db.execute("SELECT count(*) AS n FROM trade_calendar").fetchone()["n"] == 1
        )


def test_namespace_and_fallback(monkeypatch):
    """同名板块隔离保存，成交量和价格映射不能替换来源。"""
    from guanlan.collection import boards, public
    from guanlan.collection.catalog import candidates

    plan = {"source": "auto", "targets": {"industry": ["半导体"]}}
    assert boards.subjects("行业日线", plan) == ["半导体", "同花顺 · 半导体"]
    assert boards.subjects("行业成员", plan) == ["半导体", "新浪 · 半导体"]
    assert candidates("auto", "行情快照", "SH") == ["tencent", "sina"]
    assert candidates("auto", "行情快照", "HK") == ["tencent"]
    day = datetime.now(ZONE).date()

    def fake(call, name, params):
        assert name == "ths:行业日线"
        yield (
            0,
            {"日期": str(day), "开盘价": 10, "收盘价": 11, "最高价": 12, "最低价": 9},
        )

    monkeypatch.setattr(public, "sdk", fake)
    row = next(boards.history(None, "行业日线", day, day, plan))
    assert row["subject"] == "同花顺 · 半导体" and row["original"]["收盘"] == 11

    def fetch(url, params):
        if "newFLJK" in url:
            return httpx.Response(
                200, content='var s={"sample":"sample,半导体,1"}'.encode("gb18030")
            )
        if "Count" in url:
            return httpx.Response(200, json="1")
        return httpx.Response(
            200, json=[{"symbol": "sh600001", "code": "600001", "name": "测试"}]
        )

    (member,) = boards.members(fetch, "行业成员", day, plan)
    assert member["subject"] == "新浪 · 半导体" and member["record_id"] == "600001"


def test_limit_evidence(monkeypatch):
    """仅统计授权交集中的有效限价，不从昨收猜测缺失行情。"""
    from guanlan.collection import query, recovery

    day = datetime.now(ZONE).date()
    symbols = ["SH.600001", "SH.600002", "SH.600003"]
    monkeypatch.setattr(
        query,
        "browse_scope",
        lambda db, name, *args: {
            "symbols": symbols if name == "日线" else symbols[:2],
            "markets": ["SH"],
            "lo": day,
            "hi": day,
        },
    )

    class Local:
        def execute(self, *args):
            return self

        def fetchone(self):
            return {"d": day}

        def facts(self, table, sql, params, **kwargs):
            assert params == [symbols[:2], day]
            if table == "daily_bar":
                return [{"symbol": s, "closing": 11} for s in symbols[:2]]
            return [
                {"symbol": symbols[0], "limit_up": 11, "limit_down": 9},
                {"symbol": symbols[1], "limit_up": 11, "limit_down": 0},
            ]

    assert recovery.local_limits(Local(), {}) == {
        "day": day,
        "total": 2,
        "known": 1,
        "up": 1,
        "down": 0,
    }


def test_recovery_scope_revoked(cfg):
    """派发后撤销或重建的自选授权不得继续出站。"""
    task = {"payload": {"recovery_members": {"SH.600001": "old"}}}
    with cfg.db() as db, pytest.raises(engine.Stopped):
        engine.guard(db, task, 0)


def test_wait_once_renews_and_stops(monkeypatch):
    now = 0
    beats = []

    def sleep(seconds):
        nonlocal now
        now += seconds

    monkeypatch.setattr(reliability, "monotonic", lambda: now)
    monkeypatch.setattr(reliability, "sleep", sleep)
    state = reliability.Backoff()
    key = ("cninfo", "事件索引")
    for _ in range(3):
        state.record(*key, "network_error")
    state.wait_once(*key, lambda: beats.append(now))
    assert beats == list(range(5, 61, 5))
    assert not state.blocked(*key)
    state.record(*key, "network_error")
    state.wait_once(*key, lambda: pytest.fail("不应再次等待"))
    assert state.blocked(*key)

    other = ("eastmoney", "资金分档")
    for _ in range(3):
        state.record(*other, "network_error")

    def cancel():
        raise engine.Stopped()

    with pytest.raises(engine.Stopped):
        state.wait_once(*other, cancel)
    assert now == 65


def test_history_probe_priority(monkeypatch):
    """软退避只使用同市场成功来源，保留故障恢复和其他候选。"""
    now = 0
    monkeypatch.setattr(reliability, "monotonic", lambda: now)
    state = reliability.Backoff()
    sources = ["eastmoney", "baostock", "tencent"]
    key = sources[0], "日线"
    state.daily_backup["SH"] = "baostock"
    for _ in range(3):
        state.record(*key, "network_error")
    now = 60
    assert state.daily_order("SH", sources) == sources
    for delay in (120, 240, 300, 300):
        state.record(*key, "network_error")
        now += delay - 1
        assert not state.blocked(*key)
        assert state.daily_order("SH", sources) == ["baostock", "eastmoney", "tencent"]
        assert state.daily_order("SZ", sources) == sources
        assert state.daily_order("SH", ["eastmoney"]) == ["eastmoney"]
        now += 1
        assert state.daily_order("SH", sources) == sources
    state.record(*key, None)
    assert state.daily_order("SH", sources) == sources


def test_plan_log_window(cfg):
    """一次派发同组，旧终态清理后保留最小重试依据，长时间排队仍可见。"""
    from guanlan.collection import plans

    assert cfg.job_detail_days == 7
    with cfg.db() as db:
        db.execute("""INSERT INTO job(kind,schedule_code,request_key,payload,state,created,finished_at,result)
            SELECT 'collection',owner,'plan:close:'||batch||':'||owner,'{"plan_code":"close"}',
            CASE WHEN age IS NULL THEN 'queued' ELSE 'partial' END,now()-interval '10 days',
            now()-age*interval '1 day','[{"dataset":"日线","symbol":"SH.600519","market":"SH",
            "error":"incomplete","attempts":[{}]}]' FROM (VALUES
            ('prices','old',8),('boards','a',6),('universe','a',6),('boards','b',NULL)) t(owner,batch,age)""")
        db.execute("""INSERT INTO dragon_run VALUES
            ('daily','old','SH','完成','历史明细',now()-interval '8 days')""")
        rows = plans.recent_jobs(db, "close")
        assert len(rows) == 3 and rows[1]["batch_id"] == rows[2]["batch_id"] != rows[0]["batch_id"]
        reliability.compact(db, 7)
        assert db.execute("SELECT detail FROM dragon_run WHERE slot='old'").fetchone()["detail"] == ""
        assert schedules.list_logs(db, "prices") == []
        old = db.execute("SELECT result,payload FROM job WHERE schedule_code='prices'").fetchone()
        assert old["result"] is None
        assert old["payload"]["retry_targets"] == [
            {"dataset": "日线", "market": "SH", "symbol": "SH.600519", "error": True}
        ]
        assert all(r["result"] for r in plans.recent_jobs(db))


def test_stock_log_plan_scope(cfg):
    """单股跨计划任务在全局仅出现一次，按计划查询只返回所属指标及异常。"""
    from guanlan.collection import plans
    from psycopg.types.json import Jsonb

    groups = {"股本": "reference", "利润表": "reports", "估值": "reports"}
    payload = {"stock_plans": ["base", "finance", "close"], "stock_symbol": "SH.600519",
               "selection": {"datasets": list(groups)},
               "stock_policies": {ds: {"group": group} for ds, group in groups.items()}}
    items = [{"dataset": ds, "error": "no_data" if ds == "利润表" else None} for ds in groups]
    with cfg.db() as db:
        db.execute("""INSERT INTO job(kind,request_key,payload,state,dataset_progress,result)
                    VALUES ('collection','mixed',%s,'partial',%s,%s)""",
                   (Jsonb(payload), Jsonb(items), Jsonb(items)))
        row, = plans.recent_jobs(db)
        assert row["dataset_plans"] == {"股本": "base", "利润表": "finance", "估值": "close"}
        assert "stock_policies" not in row
        for item in items:
            ds = item["dataset"]
            code = row["dataset_plans"][ds]
            scoped, = plans.recent_jobs(db, code)
            assert scoped["plan_codes"] == [code]
            assert scoped["dataset_plans"] == {ds: code}
            assert scoped["dataset_progress"] == scoped["result"] == [item]

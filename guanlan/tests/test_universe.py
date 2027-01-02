"""隔离数据库校验全市场范围、行情复用和显式回填。"""

from plan_data import save_plan
from plan_data import configure, run_dataset
from datetime import date, datetime

import pytest
from fact_seed import bars, revise
from fastapi.testclient import TestClient
from guanlan import jobs, purge, watchlist
from guanlan.api import create_app
from guanlan.collection import engine, universe, plans
from guanlan.market.windows import ZONE

DAY = date(2026, 1, 8)


def seed_market(db):
    db.execute("""INSERT INTO job(kind,request_key,payload,state)
        VALUES ('collection','fixture','{}','succeeded');
        INSERT INTO security_master(market,symbol,business_date,provider,identity_key,job_id,name,list_date)
        VALUES ('SH','SH.600004','2026-01-05','csv','a',1,'样本','2026-01-02'),
               ('SH','SH.600005','2026-01-05','csv','b',1,'缺数','2026-01-02'),
               ('SH','SH.900001','2026-01-05','csv','c',1,'非A股','2026-01-02');
        INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
        VALUES ('SH','2026-01-08','2026-01-08','csv','a',1,true)""")
    bars(db, "SH.600004", date(2026, 1, 2), 7)


def test_universe(cfg, monkeypatch):
    with cfg.db() as db:
        seed_market(db)
        engine._advance_cursors(db, "日线", "SH", ["SH.600004"], date(2026,1,2), DAY)
        assert not universe.missing(db, "SH.600004", DAY, 5, True)
        assert universe.status(db, ["SH"], DAY)[0]["received"] == 1
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        assert c.get("market-coverage").is_success
        plan = {
            "source": "tencent",
            "datasets": ["日线"],
            "exchanges": ["SH"],
            "years": 5,
        }
        assert save_plan(c, "plans/base", plan).status_code == 422
        assert save_plan(c, "plans/close", plan).is_success
        response = c.post(
            "plans/close/run?initialize=true",
            headers={"Idempotency-Key": "init"},
        )
        assert response.is_success, response.text
        with cfg.db() as db:
            assert db.execute("SELECT payload FROM job WHERE id=2").fetchone()[
                "payload"
            ]["market_symbols"] == ["SH.600004", "SH.600005"]
        assert c.post("plans/close/stop").is_success
        spec = {"blocks": [{"rules": [{"field": "ma5", "op": "gt", "value": 10}]}]}
        rows = c.post("screening/run", json=spec).json()["rows"]
        assert {r["symbol"]: r["status"] for r in rows} == {
            "SH.600004": "hit",
            "SH.600005": "missing",
        }
        with cfg.db() as db:
            db.execute("INSERT INTO watchlist_group(name) VALUES ('入选')")
        assert c.post(
            "screening/members",
            json={"symbols": ["SH.600004"], "group_id": 1},
        ).is_success
    with cfg.db() as db:
        watchlist.remove_item(db, "SH.600004")
        archive = db.execute("SELECT archived_at FROM watchlist_archive").fetchone()
        assert purge.purge_archive(db, "SH.600004", archive["archived_at"])
        assert (
            db.facts("daily_bar", "SELECT count(*) n FROM daily_bar").fetchone()["n"]
            == 7
        )
        assert not engine.enqueue(db, "close/日线",
            "unknown",
            "scheduled",
            now=datetime(2026, 1, 9, 19, tzinfo=ZONE),
        )
        assert engine.enqueue(db, "close/日线",
            "open",
            "scheduled",
            now=datetime(2026, 1, 8, 19, tzinfo=ZONE),
        )
    calls = []

    def fake_collect(cfg, task, client, symbol, *args):
        calls.append((symbol, task["daily_ranges"]))

    monkeypatch.setattr("guanlan.sync.collect", fake_collect)
    assert jobs.run_one(cfg)
    assert calls == [("SH.600005", [(DAY, DAY)])]


def test_overlap_and_browse(cfg):
    """切换日线范围替换旧授权，同一数据集只能有一个在途任务。"""
    from guanlan.collection import coverage, query
    from guanlan.collection.catalog import Selection

    with cfg.db() as db:
        seed_market(db)
        db.execute(
            "INSERT INTO watchlist_item(symbol,market,alias) VALUES ('SH.600005','SH','缺数')"
        )
        configure(db, collection=Selection(source="tencent", datasets=["日线"], years=5))
        assert query.records(db, "日线", "", None, None, 1)["total"] == 0
        configure(db, collection=Selection(source="tencent", datasets=["日线"], years=5, exchanges=["SH"]))
        assert db.execute("SELECT count(*) n FROM collection_dataset WHERE dataset='日线'").fetchone()["n"] == 1
        assert query.records(db, "日线", "", None, None, 1, universe=True)["total"] == 7
        assert (
            coverage.report(db, "日线", "", None, None, 1, universe=True)["total"] == 2
        )
        wide = run_dataset(db, "close/日线", "one", initialize=True)
        assert not run_dataset(db, "close/日线", "two")
        task = jobs.claim(db)
        assert task["id"] == wide
        assert not jobs.claim(db)
        assert jobs.publish(db, task, 100, [])
        assert not jobs.claim(db)


def test_extended_market_inputs(cfg, monkeypatch):
    """冻结沪市名录，用离线源检查状态优先、历史股本、估值、资金、财务及共享保护。"""
    from guanlan.collection.catalog import Selection
    from guanlan.collection.tet import Fetcher
    from guanlan.screening.catalog import Screen
    from guanlan.screening.engine import run

    periods = []

    def fetch(q, *args):
        if q.dataset in ("股本", "指标"):
            periods.append(q.dataset)
        sym = q.symbols[0]
        base = {"security_id": sym, "trade_date": str(DAY)}
        if q.dataset == "交易状态":
            yield {**base, "risk_tag": "0", "suspended": sym.endswith("5")}
        elif q.dataset == "股本":
            for day, shares in [("2025-01-01", 20), ("2026-01-02", 100)]:
                yield {
                    "security_id": sym,
                    "effective_date": day,
                    "total_shares": shares,
                    "tradable_shares": 60,
                }
        elif q.dataset == "估值":
            yield {**base, "basis": "TTM/MRQ", "pe": 9, "market_cap": 999}
        elif q.dataset == "指标":
            yield {
                "security_id": sym,
                "report_period": "2025-12-31",
                "basis": "年报",
                "roe": 0.13,
            }
        elif q.dataset == "资金分档":
            yield {**base, "bucket": "主力", "net": 100}
        else:
            raise AssertionError(q)

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    # 模拟全市场交易状态截面，避免测试访问外部接口。
    def statuses(call, ds, market, symbols, start, end, cache):
        if ds == "日历":
            from datetime import timedelta
            for i in range((end-start).days+1):
                day=start+timedelta(days=i)
                yield {"calendar_date":str(day),"is_open":day==DAY}
            return
        assert ds == "全市场交易状态"
        for symbol in ["SH.600004","SH.600005"]:
            yield {"security_id":symbol,"trade_date":str(end),"risk_tag":"0","suspended":symbol.endswith("5")}
    monkeypatch.setattr(engine.feeds,"baostock",statuses)
    monkeypatch.setattr(engine.CollectionClient,"request",lambda *args,**kwargs: (_ for _ in ()).throw(ValueError("network_error")))
    with cfg.db() as db:
        seed_market(db)
        engine._advance_cursors(db, "日线", "SH", ["SH.600004"], date(2026,1,2), DAY)
        db.execute("""INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
                     SELECT 'SH',d,d,'csv',d::text,1,false FROM generate_series(
                       '2026-01-02'::date,'2026-01-07'::date,'1 day'::interval) d""")
        revise(db, "UPDATE daily_bar SET turnover=0.10")
        plan = Selection(
            source="auto",
            exchanges=["SH"],
            years=5,
            datasets=["日线", "股本", "估值", "交易状态", "资金分档", "指标"],
        )
        configure(db, collection=plan)
    for key, hour in (("extra",19),("same-day",20)):
        with cfg.db() as db:
            ids = plans.dispatch(db,"close",key,datetime(2026,1,8,hour,tzinfo=ZONE))
            assert len(ids) == len(plan.datasets)
        for _ in ids:
            assert jobs.run_one(cfg)
        with cfg.db() as db:
            rows = db.execute("SELECT state,result FROM job WHERE id=ANY(%s)",(ids,)).fetchall()
            for row in rows:
                assert row["state"]=="succeeded", str(row)
            assert db.execute("SELECT count(*) n FROM share_capital").fetchone()["n"] == 4
            assert len(periods) == 4
    with cfg.db() as db:
        db.execute("""INSERT INTO share_capital(market,symbol,business_date,provider,identity_key,job_id,total_shares,tradable_shares)
             VALUES('SH','SH.600004','2026-01-09','csv','future',1,800,500)""")
        expected = {
            "float_cap": 720,
            "market_cap": 999,
            "total_shares": 100,
            "tradable_shares": 60,
            "pe": 9,
            "roe": 13,
            "main_net": 100,
            # 三角分布的均值为 (最低 + 最高 + 众数) / 3，允许网格积分误差。
            "average_cost": pytest.approx((5 + 32 + 14.75) / 3, abs=1e-5),
        }
        spec = Screen(
            exclude_st=True,
            exclude_suspended=True,
            blocks=[
                {"rules": [{"field": k, "op": "gt", "value": 0} for k in expected]}
            ],
        )
        (row,) = run(db, spec)["rows"]
        assert row["status"] == "hit"
        assert row["estimated"] == ["float_cap"]
        assert {k: row["values"][k] for k in expected} == expected
        revise(db, "UPDATE security_status SET risk_tag=NULL WHERE symbol='SH.600004'")
        assert run(db, spec)["rows"][0]["status"] == "missing"
        revise(db, "UPDATE security_status SET risk_tag='1' WHERE symbol='SH.600004'")
        assert not run(db, spec)["rows"]
        watchlist.add_items(db, watchlist.WatchlistAddRequest(symbols=["SH.600004"]))
        watchlist.remove_item(db, "SH.600004")
        stamp = db.execute("SELECT archived_at FROM watchlist_archive").fetchone()[
            "archived_at"
        ]
        assert purge.purge_archive(db, "SH.600004", stamp)
        assert db.facts(
            "valuation_daily", "SELECT 1 FROM valuation_daily WHERE symbol='SH.600004'"
        ).fetchone()


def test_board_directory(cfg, monkeypatch):
    """全目录成员突破手工 20 项限制，按批次写入，目录为空不能使用示例。"""
    from guanlan.collection import public, query
    from guanlan.collection.catalog import Selection

    calls = []

    from guanlan.collection import ths_boards
    def extract(call, ds, start, end, cache, symbols=()):
        name = next(iter(cache["targets"].values()))[0]
        calls.append(ds)
        yield public.map_row(ds,name,end,{"名称":"样本","代码":"600004"})
    monkeypatch.setattr(ths_boards,"extract",extract)
    with cfg.db() as db:
        seed_market(db)
        plan = Selection(
            source="auto", years=1, datasets=["同花顺行业成员", "同花顺概念成员"], all_boards=["同花顺行业成员","同花顺概念成员"]
        )
        configure(db, collection=plan)
        empty = engine.enqueue(db, "base/同花顺行业成员", "empty", "manual")
    assert jobs.run_one(cfg)
    assert not calls
    with cfg.db() as db:
        result = db.execute("SELECT result FROM job WHERE id=%s", (empty,)).fetchone()["result"]
        assert result[0]["error"] == "directory_unavailable"
        db.execute("""INSERT INTO public_ths_directory(market,business_date,provider,identity_key,job_id,name,board_code,board_type)
        SELECT 'SH',current_date-1,'ths',i::text,1,'板块'||i,i::text,CASE WHEN i=22 THEN 'concept' ELSE 'industry' END
        FROM generate_series(1,22) i""")
        ids = plans.dispatch(db,"base","all",datetime.now(ZONE),manual=True)
        assert len(ids)==2
    for _ in ids:
        assert jobs.run_one(cfg)
    assert calls == ["同花顺行业成员"]*21+["同花顺概念成员"]
    with cfg.db() as db:
        assert query.records(db, "同花顺行业成员", "", None, None, 1)["total"] == 21
        assert query.records(db, "同花顺概念成员", "", None, None, 1)["total"] == 1


def test_scheduled_gaps(cfg):
    """实收首尾之间存在空洞，未知、停牌和已有日期均不重抓。"""
    with cfg.db() as db:
        seed_market(db)
        db.execute("""INSERT INTO trade_calendar(market,business_date,calendar_date,provider,identity_key,job_id,is_open)
            SELECT 'SH',d,d,'csv',d::text,1,true FROM generate_series(
            '2026-01-04'::date,'2026-01-07'::date,interval '1 day') d;

            """)
        db.merge(
            "security_status",
            [
                {
                    "market": "SH",
                    "symbol": "SH.600004",
                    "business_date": "2026-01-04",
                    "provider": "csv",
                    "identity_key": "s",
                    "job_id": 1,
                    "suspended": True,
                }
            ],
        )
        revise(
            db, "DELETE FROM daily_bar WHERE day BETWEEN '2026-01-03' AND '2026-01-06'"
        )
        assert universe.scheduled_gaps(db, "日线", "SH.600004", date(2025, 1, 8), DAY) == [
            (date(2026, 1, 5), date(2026, 1, 6))
        ]
        assert universe.scheduled_gaps(db, "日线", "SH.600005", date(2025, 1, 8), DAY) == [
            (date(2026, 1, 4), DAY)
        ]


def test_minute_overlap(cfg, monkeypatch):
    """两个 Worker 不能同时领取重叠分钟计划，重复派发不会入队，下次刷新仍访问来源。"""
    from guanlan.collection.catalog import Selection
    from guanlan.collection.tet import Fetcher

    calls = []

    def fetch(q, *args):
        calls.append(q.dataset)
        yield {
            "security_id": "SH.600004",
            "interval": "5m",
            "end_at": "2026-01-08T10:00:00+08:00",
            "open": 10,
            "high": 11,
            "low": 9,
            "close": 10,
            "volume": 100,
        }

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    now = datetime(2026, 1, 8, 10, 1, tzinfo=ZONE)
    with cfg.db() as db:
        db.execute(
            "INSERT INTO watchlist_item(symbol,market,alias) VALUES ('SH.600004','SH','样本')"
        )
        configure(db, collection=Selection(source="sina", datasets=["分钟"], years=1))
        assert engine.enqueue(db, "live/分钟", "minute", "scheduled", now=now, operation="history")
        assert not engine.enqueue(db, "live/分钟", "duplicate", "scheduled", now=now, operation="history")
    with cfg.db() as db:
        first = jobs.claim(db)
        with cfg.db() as other:
            assert jobs.claim(other) is None
    with cfg.db() as db:
        assert jobs.claim(db) is None
    engine.run(cfg, first)
    with cfg.db() as db:
        results = db.execute("SELECT state,result FROM job ORDER BY id").fetchall()
        assert all(r["state"] == "succeeded" for r in results), results
        assert engine.enqueue(db, "live/分钟", "refresh", "scheduled", now=now, operation="history")
    assert jobs.run_one(cfg)
    assert calls == ["分钟", "分钟"]
    with cfg.db() as db:
        assert (
            db.facts("minute_bar", "SELECT count(*) AS n FROM minute_bar").fetchone()[
                "n"
            ]
            == 1
        )


def test_latest_period_requests():
    """手动更新只取一条，初始化保留历史容量，定时请求传递水位范围。"""
    import httpx
    from guanlan.collection.feeds_ext import eastmoney_ext

    requests = []

    def call(url, params):
        requests.append(params)
        return httpx.Response(200, json={"result": {"data": []}})

    for dataset, key, size in [("股本", "pageSize", 500), ("指标", "ps", 200)]:
        for latest in (True, False):
            list(
                eastmoney_ext(
                    call,
                    dataset,
                    "SH",
                    ["SH.600004"],
                    DAY,
                    DAY,
                    {"latest_only": latest},
                )
            )
            assert requests[-1][key] == (1 if latest else size)
            assert (str(DAY) in requests[-1]["filter"]) == latest

        list(eastmoney_ext(
            call, dataset, "SH", ["SH.600004"], date(2025, 1, 1), DAY,
            {"period_window": True},
        ))
        assert "2025-01-01" in requests[-1]["filter"]
        assert str(DAY) in requests[-1]["filter"]


def test_universe_history_priority(cfg, monkeypatch):
    """首次也补超过两周的历史，截止日停牌仅跳过当天，手动更新不补历史。"""
    from guanlan.collection.catalog import Selection

    old = date(2025, 11, 3)
    with cfg.db() as db:
        seed_market(db)
        db.execute("UPDATE security_master SET list_date='2025-10-01'")
        db.execute("""INSERT INTO trade_calendar
            (market,business_date,calendar_date,provider,identity_key,job_id,is_open)
            SELECT 'SH',d,d,'csv',d::text,1,true FROM unnest(
            ARRAY['2024-12-03','2025-09-30','2025-11-03']::date[]) d""")
        db.merge("security_status", [{
            "market": "SH", "symbol": "SH.600004", "business_date": DAY,
            "provider": "csv", "identity_key": "halt", "job_id": 1, "suspended": True,
        }])
        configure(db, collection=Selection(
            source="tencent", exchanges=["SH"], years=1, datasets=["日线"],
        ))
        assert universe.scheduled_gaps(db, "交易状态", "SH.600005", old, DAY) == [
            (old, old), (DAY, DAY)
        ]
        for dataset in ("估值", "资金分档"):
            assert universe.scheduled_gaps(db, dataset, "SH.600004", old, DAY) == [(old, old)]
        assert universe.sparse_ranges(
            db, "复权因子", "SH.600005", date(2025, 1, 8), DAY,
            (date(2025, 1, 1), old),
        ) == [(date(2025, 11, 4), DAY)]

    calls = []

    def collect(cfg, task, client, symbol, *args):
        calls.append((symbol, task["daily_ranges"]))

    monkeypatch.setattr("guanlan.sync.collect", collect)
    for trigger in ("scheduled", "manual"):
        with cfg.db() as db:
            assert engine.enqueue(db, "close/日线", trigger, trigger, now=datetime(2026, 1, 8, 19, tzinfo=ZONE)
            )
        assert jobs.run_one(cfg)
        if trigger == "scheduled":
            assert calls == [
                ("SH.600004", [(old, old)]),
                ("SH.600005", [(old, old), (DAY, DAY)]),
            ]
            calls.clear()
        else:
            assert calls == [("SH.600005", [(DAY, DAY)])]


def test_single_stock_without_calendar_and_sparse_extension(cfg):
    """港股无日历时使用边界水位。共享股本扩档与追补均不请求中间已覆盖区间。"""
    lo, hi = date(2020, 1, 1), date(2026, 1, 1)
    with cfg.db() as db:
        seed_market(db)
        stock = "HK.00700"
        assert universe.scheduled_gaps(db, "日线", stock, lo, hi, single=True) == [(lo, hi)]
        bars(db, stock, date(2022, 3, 1), 10, currency="HKD")
        engine._advance_cursors(db, "日线", "HK", [stock], lo, hi)
        assert universe.scheduled_gaps(db, "日线", stock, lo, hi, single=True) == []
        assert universe.scheduled_gaps(
            db, "日线", stock, lo, hi, single=True, force=True
        ) == [(lo, hi)]
        db.execute("""INSERT INTO share_capital
            (market,symbol,business_date,provider,identity_key,job_id,total_shares)
            VALUES ('SH','SH.600004','2022-03-01','csv','a',1,100),
                   ('SH','SH.600004','2025-03-01','csv','b',1,200)""")
        cursor = (date(2022, 1, 1), date(2025, 12, 31))
        assert universe.sparse_ranges(db, "股本", "SH.600004", lo, hi, cursor) == [
            (lo, date(2022, 3, 1)), (date(2025, 3, 1), hi)
        ]
        assert universe.sparse_ranges(db, "复权因子", "SH.600004", lo, hi, cursor) == [
            (lo, date(2021, 12, 31)), (hi, hi)
        ]


def test_board_scope_per_dataset(cfg, monkeypatch):
    """同花顺行业日线全目录与同花顺概念日线手选共存，来源与日期范围独立核对。"""
    from guanlan.collection import public, ths_boards
    from guanlan.collection.catalog import THS_KINDS, Selection, candidates
    assert set(THS_KINDS) == {"同花顺行业日线", "同花顺概念日线", "同花顺行业成员", "同花顺概念成员"}
    assert all(candidates("auto", ds, "SH") == ["ths"] for ds in THS_KINDS)
    calls = []
    def extract(call, ds, start, end, cache, symbols=()):
        name = cache["targets"][THS_KINDS[ds]][0]
        calls.append((ds,name))
        yield public.map_row(ds,name,end,{"日期":str(end),"收盘":12.3})
    monkeypatch.setattr(ths_boards,"extract",extract)
    with cfg.db() as db:
        seed_market(db)
        configure(db, collection=Selection(
            source="auto", years=1, datasets=["同花顺行业日线", "同花顺概念日线"],
            all_boards=["同花顺行业日线"], targets={"ths_concept": ["人工智能"]},
        ))
        db.execute("""INSERT INTO public_ths_directory(market,business_date,provider,identity_key,job_id,name,board_type,board_code)
            SELECT 'SH',current_date-1,'ths',i::text,1,'板块'||i,'industry',i::text FROM generate_series(1,11) i""")
        db.execute("""INSERT INTO public_ths_directory(market,business_date,provider,identity_key,job_id,name,board_type,board_code)
            VALUES ('SH',current_date,'csv','other',1,'不同分类','industry','123456')""")
        ids = plans.dispatch(db,"close","categories",datetime.now(ZONE),manual=True)
        assert len(ids)==2
    for job in ids:
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            row = db.execute("SELECT state,result FROM job WHERE id=%s", (job,)).fetchone()
            assert row["state"] == "succeeded", row["result"]
    assert calls[-1] == ("同花顺概念日线", "人工智能")
    assert {name for _,name in calls[:-1]} == {f"板块{i}" for i in range(1,12)}


def test_board_plans_keep_independent_directory_scopes(cfg):
    """更新单个计划时保留其他计划的目录范围，手选可随时切回。"""
    from guanlan.collection import plans

    def update(code, names, full):
        data = plans.Change(
            revision=0, enabled=False, schedule_type="daily", config={"time": "16:00"},
            datasets={ds: {"source":"auto", "years":1, "datasets":[ds],
                      "all_boards":[ds] if ds in full else [],"targets":{"ths_concept":["人工智能"]}}
                      for ds in names})
        plans.save_datasets(db,code,data.datasets)

    with cfg.db() as db:
        update("base", ["同花顺行业成员", "同花顺概念成员"], ["同花顺行业成员"])
        update("close", ["同花顺概念日线"], ["同花顺概念日线"])
        update("close", ["同花顺概念日线"], [])
        saved = db.execute("SELECT settings FROM collection_dataset WHERE code='base/同花顺行业成员'").fetchone()
        plan = saved["settings"]["collection"]
        assert universe.full_boards(plan) == {"同花顺行业成员"}
        assert plan["targets"]["ths_concept"] == ["人工智能"]

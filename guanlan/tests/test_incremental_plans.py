"""所有计划的策略覆盖、中断后按水位恢复和来源请求裁剪，仅使用隔离数据。"""

from datetime import date, datetime, timedelta

import pytest
from fact_seed import bars
from guanlan import jobs, schedules
from guanlan.collection import engine, feeds_ext, public
from guanlan.collection.catalog import GROUPS, OWNER, Selection
from guanlan.collection.tables import INCREMENTAL_STRATEGY, incremental_ranges
from guanlan.collection.tet import Fetcher
from guanlan.market.windows import ZONE

NOW = datetime(2026, 6, 10, 19, tzinfo=ZONE)
DAY = NOW.date()
A, B = "SH.600001", "SH.600002"


def run(cfg, code, key, now=NOW):
    with cfg.db() as db:
        assert engine.enqueue(db, code, key, "manual", now=now)
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        return db.execute("SELECT * FROM job WHERE request_key=%s", (key,)).fetchone()


def test_every_plan_has_incremental_policy():
    assert len(GROUPS) == 13 and len(OWNER) == 103
    assert set(INCREMENTAL_STRATEGY) == set(OWNER)
    for ds, strategy in INCREMENTAL_STRATEGY.items():
        if strategy == "period_upsert":
            old = date(2021, 1, 1)
            latest = DAY - timedelta(days=1)
            assert incremental_ranges(ds, old, DAY, old, latest) == [
                (latest - timedelta(days=366), DAY)
            ]
            assert incremental_ranges(ds, old, DAY, date(2023, 1, 1), latest)[0] == (
                old,
                date(2023, 1, 1),
            )


@pytest.mark.parametrize("change", ["resume", "source", "date", "years"])
def test_fixed_stock_cursor(cfg, monkeypatch, change):
    calls, starts = [], []

    def fetch(q, *_):
        (symbol,) = q.symbols
        calls.append(symbol)
        starts.append(q.start)
        if len(calls) == 2:
            with cfg.db() as db:
                assert schedules.stop_active(db, "reports")
        yield {
            "security_id": symbol,
            "trade_date": str(q.end),
            "basis": "TTM/MRQ",
            "pe": 10,
        }

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    plan = Selection(source="eastmoney", datasets=["估值"], symbols=[A, B], years=1)
    with cfg.db() as db:
        schedules.update_task(db, "reports", collection=plan)
    assert run(cfg, "reports", "pause")["state"] == "cancelled"
    with cfg.db() as db:
        assert [r["symbol"] for r in db.execute("SELECT symbol FROM sync_cursor")] == [
            A
        ]
        if change in ("source", "years"):
            updated = {"source": "baostock"} if change == "source" else {"years": 2}
            schedules.update_task(
                db, "reports", collection=plan.model_copy(update=updated)
            )
    job = run(cfg, "reports", "resume", NOW + timedelta(days=int(change == "date")))
    assert job["state"] == "succeeded", job["result"]
    # 扩档的首股分历史前段和近期修订两次请求，未提交的次股从完整范围开始。
    expected = {"years": [A, A, B]}
    assert calls[2:] == expected.get(change, [A, B])
    if change == "resume":
        assert starts[2] > starts[0] and starts[3] == starts[1]


def test_public_periods_and_targets():
    start = date(2020, 1, 1)
    end = date(2026, 6, 30)
    history = {start, date(2026, 6, 29)}
    params = list(
        public.requests_for(
            "同花顺行业日线", [], start, end, {"ths_industry": ["甲", "乙"]}, {"甲": history}
        )
    )
    assert [p["start_date"] for _, _, p in params] == ["20260622", "20200101"]
    dates = {date(2020, m, d) for m, d in [(3, 31), (6, 30), (9, 30), (12, 31)]}
    args = list(
        public.requests_for(
            "基金股票组合",
            [],
            start,
            end,
            {"fund": ["000001", "000002"]},
            {"000001": dates},
        )
    )
    assert not any(s == "000001" and kw["date"] == "2020" for s, _, kw in args)
    assert any(s == "000002" and kw["date"] == "2020" for s, _, kw in args)
    name = "商誉减值专题"
    periods = {
        d for _, d, _ in public.requests_for(name, [], start, end, {}, {name: dates})
    }
    assert not dates.intersection(periods) and end in periods


def test_board_resume(cfg, monkeypatch):
    batches = []

    from guanlan.collection import ths_boards
    def extract(call, ds, start, end, cache, symbols=()):
        name = cache["targets"]["ths_industry"][0]
        batches.append(name)
        if len(batches)==2:
            with cfg.db() as db:
                schedules.stop_active(db,"boards")
        yield public.map_row(ds,name,end,{"名称":"股票","代码":"600004"})
    monkeypatch.setattr(ths_boards,"extract",extract)
    with cfg.db() as db:
        db.execute("""INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','fixture','{}','succeeded');
        INSERT INTO public_ths_directory(market,business_date,provider,identity_key,job_id,name,board_code,board_type)
        SELECT 'SH',current_date-1,'ths',i::text,1,'板块'||i,i::text,'industry' FROM generate_series(1,21) i""")
        schedules.update_task(
            db,
            "boards",
            collection=Selection(
                source="auto", years=1, datasets=["同花顺行业成员"], all_boards=["同花顺行业成员"]
            ),
        )
    now = datetime.now(ZONE)
    assert run(cfg, "boards", "pause", now)["state"] == "cancelled"
    resumed = run(cfg, "boards", "resume", now)
    assert resumed["state"] == "succeeded", resumed["result"]
    # 成员为完整快照，重新观测全部批次。
    assert batches[:2] == batches[2:4]
    assert len(batches) == 23


def test_chips_skip_and_revision(cfg):
    with cfg.db() as db:
        db.execute(
            "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','fixture','{}','succeeded')"
        )
        bars(db, A, DAY - timedelta(days=10), 11, turnover=0.1)
        schedules.update_task(
            db,
            "flows",
            collection=Selection(
                source="auto", datasets=["筹码分布"], symbols=[A], years=1
            ),
        )
    assert run(cfg, "flows", "first")["state"] == "succeeded"
    repeat = run(cfg, "flows", "repeat")
    assert repeat["result"][0].get("skipped") == "covered", repeat["result"]
    with cfg.db() as db:
        bars(db, A, DAY - timedelta(days=2), 1, turnover=0.2, closing=16)
    changed = run(cfg, "flows", "changed")
    assert changed["result"][0]["received"] == 3, changed["result"]


def test_page_limit_cannot_mark_complete():
    class Reply:
        def json(self):
            return {"result": {"pages": 10, "data": [{"k": 1}]}}

    with pytest.raises(ValueError, match="incomplete"):
        list(feeds_ext._em_pages(lambda *a, **k: Reply(), "sample", {}, max_pages=3))


def test_new_board_does_not_inherit_existing_window(cfg, monkeypatch):
    """新板块独立按实际覆盖年份补采。"""
    from guanlan.collection import ths_boards
    requested = []

    def extract(call, ds, start, end, cache, symbols=()):
        name = cache["targets"]["ths_industry"][0]
        requested.append((name, cache["ths_years"]))
        yield public.map_row(ds,name,end,{"日期":str(end),"收盘":12.3})
    monkeypatch.setattr(ths_boards,"extract",extract)
    for n, subjects in enumerate([["能源"], ["能源", "银行"]]):
        with cfg.db() as db:
            schedules.update_task(db,"boards",collection=Selection(source="auto",datasets=["同花顺行业日线"],years=3,targets={"ths_industry":subjects}))
        result = run(cfg, "boards", "day-" + str(n), NOW + timedelta(days=n))
        assert result["state"] == "succeeded", result["result"]
    assert requested[-1]==("银行", {2023,2024,2025,2026})

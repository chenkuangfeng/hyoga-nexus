"""盘后复盘的口径、时点隔离和后验边界。"""

from datetime import date, timedelta

from guanlan.review.hotspots import STOCK, messages, radar, score
from guanlan.review.metrics import WEIGHTS, preferences, stage, timeline
from guanlan.review.report import rotation
from guanlan.review.seats import disclosures, graph

DAY = date(2026, 1, 16)
SYMBOL = "SH.600001"


def test_disclosure_identity():
    events = [
        {"event_id": str(i), "reason": reason}
        for i, reason in enumerate(("换手", "涨幅", "连续三个交易日"))
    ]
    rows = [
        {
            "event_id": str(i),
            "identity_key": str(i),
            "symbol": SYMBOL,
            "business_date": DAY,
            "dept_name": "营业部",
            "dept_code": "A",
            "side": "buy" if i != 1 else "sell",
            "rank": 1,
            "provider": "csv",
            "buy": 85000000,
            "sell": 32000000,
        }
        for i in range(3)
    ]
    result = disclosures(events, rows)
    assert len(result) == 2 and result[0]["net"] == 53000000
    assert result[0]["reasons"] == ["换手", "涨幅"] and result[1]["window"] == "区间"
    assert len(disclosures(events, [dict(r, dept_name="机构专用") for r in rows])) == 3
    assert disclosures(events, [dict(rows[0], buy=None)])[0]["net"] is None
    conflict = disclosures(events, [rows[0], dict(rows[1], sell=10)])[0]
    assert conflict["conflict"] and conflict["net"] is None
    peer = dict(result[0], code="B", net=-50)
    edge = graph([*result, peer])[0]
    assert (
        edge["lift"] == edge["conditional"] == 1
        and edge["events"][0]["direction"] == "反向"
    )
    flow = rotation(result, {(DAY, SYMBOL): ["甲", "乙"]}, [DAY])
    assert sum(x["current"] for x in flow) == 53000000


def test_stages_and_truncation():
    assert stage(70, 5, 0.6, 20) == "加速"
    assert stage(70, -2, 0.6, 20) == "分歧"
    assert stage(70, -6, 0.2, 75) == "退潮"
    assert stage(30, -1, 0.2, 40, True, True) == "潜伏"
    assert stage(None, 0, 0.5, 20) == "不确定"
    days = [DAY - timedelta(days=i) for i in reversed(range(26))]
    summaries = {
        d: {"up": i, "flat": 1, "down": 30 - i, "amount": i * 100}
        for i, d in enumerate(days)
    }
    pools = {
        d: [
            {
                "security_id": SYMBOL,
                "pool": "涨停",
                "streak": 1,
                "change_pct": 0.1,
                "provider": "csv",
            },
            {
                "security_id": "SH.600002",
                "pool": "炸板",
                "streak": None,
                "provider": "csv",
            },
        ]
        for d in days
    }
    result = timeline(days, summaries, pools, {}, "lightweight", WEIGHTS)
    assert (
        result["history"][19]["score"] is None
        and result["history"][-1]["score"] is not None
    )
    assert len(result["similar"]) == 5 and all(
        r["day"] < DAY for r in result["similar"]
    )
    assert (
        timeline(days, summaries, pools, {}, "pool", WEIGHTS)["history"][-1]["score"]
        is None
    )


def test_message_and_heat_versions():
    item = {
        "symbol": SYMBOL,
        "day": DAY,
        "title": "澄清公告",
        "provider": "原文",
        "category": "公告",
    }
    news = messages([item, dict(item, title="转载：澄清公告", provider="转载")])
    assert len(news) == 1 and news[0]["opposite"] and len(news[0]["sources"]) == 2
    raw = {
        key: {"key": key, "raw": {"价格": 1, "人气": rank, "成交": 20}}
        for key, rank in [("a", 10), ("b", None)]
    }
    ordered = score(raw, STOCK)
    assert ordered[0]["version"] != ordered[1]["version"] and all(
        r["rank"] == 1 for r in ordered
    )
    bar = {"amount": 200, "change_pct": 0.03}
    themes, stocks = radar(
        [DAY],
        {},
        {DAY: {SYMBOL: bar}},
        [],
        {},
        {},
        {(DAY, SYMBOL): ["当日"], (DAY + timedelta(days=1), SYMBOL): ["未来"]},
        news,
    )
    assert stocks[0]["themes"] == ["当日"] and len(themes) == 1
    assert not stocks[0]["raw"]["人气"]
    grouped = preferences(
        [DAY], {DAY: {"SZ.300001": bar, "SH.688001": bar, "BJ.920001": bar}}, {}, [], {}
    )
    assert {r["group"] for r in grouped} == {"创业板", "科创板", "北交所"}


def test_returns_and_horizon(monkeypatch):
    """实际日线只到 T+3，不能把缺少 T+5 和 T+10 的样本改成短窗。"""
    import pytest
    from guanlan.review import api

    dates = [DAY + timedelta(days=i) for i in range(4)]

    class Source:
        def __init__(self, *args):
            self.days = dates
            self.open = True

        def bars(self, symbols, full):
            return {
                day: {
                    SYMBOL: {
                        "opening": 10,
                        "high": 11.2,
                        "low": 9.8,
                        "closing": 11,
                        "change_pct": 0.1,
                        "gap": 0,
                        "adverse": -0.02,
                    }
                }
                for day in self.days
            }

        def read(self, ds, start):
            return [
                {"business_date": d, "index_id": "SH.000001", "close": 100 + i}
                for i, d in enumerate(dates)
            ]

    monkeypatch.setattr(api, "Source", Source)
    result = api.outcome(
        None,
        {
            "spec": {"day": str(DAY), "market": "SH", "mode": "pool"},
            "stocks": [],
            "seats": [],
        },
        [SYMBOL],
    )
    first, third, fifth, tenth = result["samples"]
    assert first["excess"] == pytest.approx(0.09)
    assert third["simulation"] == pytest.approx(0.331)
    assert third["adverse"] == pytest.approx(-0.02)
    assert fifth["gain"] is tenth["gain"] is None


def test_auction_cutoff(monkeypatch):
    from datetime import datetime

    from guanlan.market.windows import ZONE
    from guanlan.review.source import Source

    source = object.__new__(Source)
    source.days = [DAY]
    rows = [
        {
            "symbol": SYMBOL,
            "day": DAY,
            "auction_at": datetime(2026, 1, 16, 9, m, tzinfo=ZONE),
        }
        for m in (22, 25, 30, 59)
    ]
    monkeypatch.setattr(source, "facts", lambda *a: rows)
    assert source.auctions({SYMBOL}) == [rows[1]]


def test_renamed_theme_and_missing_popularity():
    days = [DAY - timedelta(days=1), DAY]
    official = {
        d: [
            {
                "theme_name": name,
                "theme_id": "BK01",
                "change_ratio": 0.01,
                "rising": 3,
                "falling": 1,
            }
        ]
        for d, name in zip(days, ["曾用名", "现名"], strict=True)
    }
    result, _ = radar(days, {}, {}, [], official, {}, {}, [])
    assert [item["name"] for item in result[0]["history"]] == ["曾用名", "现名"]
    assert "人气" not in result[0]["version"]


def test_sh_separate_disclosures():
    """互补金额保留原始名次，禁止跨原因拼接或推断匿名席位。"""
    events = [{"event_id": code, "reason": code} for code in ("换手", "涨幅")]
    buy = {"event_id": "换手", "identity_key": "a", "symbol": SYMBOL,
           "business_date": DAY, "dept_name": "营业部", "dept_code": "A",
           "side": "buy", "rank": 1, "provider": "eastmoney", "buy": 200, "sell": None}
    sell = dict(buy, identity_key="b", side="sell", rank=3, buy=None, sell=120)
    for rows in ([buy, sell], [sell, buy], [buy, dict(buy, event_id="涨幅"), sell, dict(sell, event_id="涨幅")]):
        seat, = disclosures(events, rows)
        assert seat["net"] == 80
        assert {r["rank"] for r in seat["details"]} == {1, 3}
    assert disclosures(events, [buy])[0]["net"] is None
    assert disclosures(events, [buy, dict(sell, event_id="涨幅")])[0]["conflict"]
    assert disclosures(events, [buy, dict(sell, buy=201)])[0]["conflict"]
    assert all(r["net"] is None for r in disclosures(events, [dict(r, dept_code="0") for r in (buy, sell)]))

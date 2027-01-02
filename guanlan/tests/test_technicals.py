"""日 K 计算和查询的时点、样本及缺数边界。"""

from datetime import date

import numpy as np
import pytest
import talib
from fact_seed import bars
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.collection.chips import distribution
from guanlan.collection.indicators import series
from guanlan.research.technicals import NAMES, analyze, cn_sma, patterns, structures


def candle(price, i=0):
    return {
        "opening": price,
        "high": price,
        "low": price,
        "closing": price,
        "volume": 10,
        "turnover": 0.2,
        "day": i,
        "calendar_open": True,
        "status": "ok",
        "provider": "csv",
    }


def test_mass_and_reset():
    flat = distribution([candle(7)], grid=True)
    assert (
        flat["weights"] == [1.0]
        and flat["average_cost"] == 7
        and flat["profit_ratio"] == 0
    )
    pair = distribution([candle(10), candle(20)], grid=True)
    assert pair["weights"][0] == pytest.approx(0.16 / 0.36)
    assert pair["profit_ratio"] == pytest.approx(0.16 / 0.36)
    assert not distribution([candle(2), candle(3) | {"turnover": None}])
    assert distribution([candle(3) | {"turnover": None}, candle(5)])["sample_days"] == 1
    curve = distribution([candle(8) | {"low": 6, "high": 10}] * 122, grid=True)
    assert len(curve["prices"]) == 150 and curve["sample_days"] == 120
    assert sum(curve["weights"]) == pytest.approx(1)
    assert curve["average_cost"] == pytest.approx(8.0)
    assert 0 < curve["concentration70"] < curve["concentration"]
    assert curve["profit_ratio"] == pytest.approx(0.5)


def test_indicators_and_patterns():
    assert set(NAMES) == {
        s[3:] for s in talib.get_function_groups()["Pattern Recognition"]
    }
    assert list(cn_sma(np.array([1.0, 4.0, 8.0]), 3)) == [1, 2, 4]
    rows = [candle(10 + i, i) for i in range(60)]
    assert not analyze(rows[:28])["standard"]["RSI"]["values"]
    result = analyze(rows[:29])
    assert result["standard"]["RSI"]["values"]["real"] == 100
    assert result["domestic"]["rsi6"] == 100
    assert result["domestic"]["bias6"] == pytest.approx(100 * (38 / 35.5 - 1))
    flat = analyze([candle(8, i) for i in range(60)])
    assert (
        flat["domestic"]["k"]
        == flat["domestic"]["j"]
        == flat["domestic"]["rsi24"]
        == 50
    )
    rows[-1]["volume"] = None
    assert not analyze(rows)["standard"]["OBV"]["values"]
    assert analyze(rows)["standard"]["SMA"]["values"]["real"] == pytest.approx(59.5)
    close = np.array([20.0, 19, 18, 17, 16, 15, 14, 13, 12, 11, 14])
    opening = close.copy()
    opening[-2:] = [13, 10]
    data = {
        "open": opening,
        "high": np.maximum(opening, close) + 1,
        "low": np.minimum(opening, close) - 1,
        "close": close,
    }
    hit = next(
        p
        for p in patterns(data, list(range(len(close))))
        if p["code"] == "CDLENGULFING"
    )
    assert hit["day"] == 10 and hit["confirmed"] and hit["trend"] < 0


def test_structures_are_causal():
    close = np.array([14.0, 13, 10, 11, 12, 13, 12, 11, 10, 11, 12, 15])
    data = {
        "high": close + 0.1,
        "low": close - 0.1,
        "close": close,
        "volume": np.ones(len(close)),
    }
    assert not structures({k: v[:-1] for k, v in data.items()})
    assert structures(data)[0]["code"] == "DOUBLE_BOTTOM"
    high = np.r_[np.full(30, 20.0), 22.0]
    data = {
        "high": high,
        "low": np.repeat([10.0, 14.0, 17.0, 21.0], [10, 10, 10, 1]),
        "close": high - 0.2,
        "volume": np.repeat([90.0, 60.0, 30.0, 80.0], [10, 10, 10, 1]),
    }
    assert {r["code"] for r in structures(data)} == {"VCP", "BREAK20"}


def test_technical_api(cfg):
    symbol = "SH.600001"
    with cfg.db() as db:
        db.execute("""INSERT INTO job(kind,request_key,payload) VALUES ('collection','bars','{}');
        INSERT INTO trade_calendar(market,business_date,provider,identity_key,job_id,is_open)
        SELECT 'SH',date '2025-01-01'+i,'csv',i::text,1,true FROM generate_series(0,11) i""")
        bars(
            db,
            symbol,
            date(2025, 1, 1),
            10,
            volume=lambda i: 0 if i == 4 else 5,
            turnover=0.1,
        )
        bars(db, symbol, date(2025, 1, 12), 1, volume=5, turnover=0.5, closing=27)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as client:
        path = f"research/technicals/{symbol}?as_of=2025-01-"
        assert client.get(path + "10").status_code == 401
        client.headers["X-Guanlan"] = "1"
        assert client.post("login", json={"password": "test-password"}).is_success
        assert client.get(path + "05").json()["status"] == "suspended"
        result = client.get(path + "10").json()
        assert (
            result["samples"] == 9
            and result["close"] == 12
            and result["domestic"]["k"] is not None
        )
        assert client.get(path + "11").json()["status"] == "gap"
        after = client.get(path + "12").json()
        assert after["samples"] == 1 and after["last_gap"] == "2025-01-11"
        assert after["chips"]["sample_days"] == 1
        assert client.get(path.replace("2025", "2999") + "01").status_code == 422
        with cfg.db() as db:
            end = date(2025, 1, 10)
            point = series(db, [symbol], "筹码分布", end, end)[0]["point"]
            assert point["average_cost"] == result["chips"]["average_cost"]


def test_status_refresh(cfg):
    from guanlan.collection.engine import normalize, store
    from guanlan.collection.indicators import chip_ranges, derive
    from guanlan.collection.tet import Window

    symbol = "SH.600001"
    start, end = date(2025, 1, 1), date(2025, 1, 4)
    window = Window("local", "筹码分布", "SH", (symbol,), start, end)
    with cfg.db() as db:
        db.execute(
            "INSERT INTO job(kind,request_key,payload) VALUES ('collection','bars','{}')"
        )
        bars(db, symbol, start, 4, turnover=0.1, volume=10)
    with cfg.db() as db:
        rows = [
            dict(zip("kdsb", normalize("筹码分布", "SH", row), strict=True))
            for row in derive(db, window)
        ]
        store(db, {"id": 1}, "筹码分布", "SH", "local", rows)
        db.execute(
            """INSERT INTO collection_cursor(dataset,market,symbol,checked_from,checked_until,last_synced_at)
            VALUES ('筹码分布','SH',%s,%s,%s,clock_timestamp())""",
            (symbol, start, end),
        )
    with cfg.db() as db:
        assert chip_ranges(db, symbol, start, end) == []
        db.merge(
            "security_status",
            [
                {
                    "symbol": symbol,
                    "market": "SH",
                    "provider": "csv",
                    "business_date": "2025-01-02",
                    "identity_key": "status",
                    "job_id": 1,
                    "suspended": True,
                }
            ],
        )
    with cfg.db() as db:
        assert chip_ranges(db, symbol, start, end) == [(date(2025, 1, 2), end)]
        rows = list(derive(db, window))
        assert rows[1]["missing"] == "unavailable" and "average_cost" not in rows[1]
        assert rows[-1]["sample_days"] == 3


def test_confirmed_periods_and_gap():
    from guanlan.research.technicals import periods

    rows = [candle(p,date.fromisoformat(day)) for p,day in enumerate(
        ["2025-12-23","2025-12-29","2026-01-02","2026-01-05","2026-02-02"],1)]
    _,week,month = periods(rows)
    assert week["samples"] == 2
    assert month["opening"] == 3 and month["closing"] == 4
    assert month["volume"] == 20 and month["confirmed"] == date(2026,2,2)
    assert periods(rows[:-1])[1]["closing"] == 3
    assert periods(rows[:-1])[2]["samples"] == 0
    rows[2]["status"] = "gap"
    assert analyze(rows)["periods"][1]["samples"] == 0


def test_divergence_confirmation():
    from guanlan.research.technicals import divergence

    close = np.array([*range(1,18),12,13,14,18,17,16],dtype=float)
    days = list(range(len(close)))
    assert not divergence(close[:-1],days[:-1])
    signal = divergence(close,days)[0]
    assert (signal["first"],signal["second"]) == (16,20)
    assert signal["rsi"][0] > signal["rsi"][1]


def test_stroke_evidence():
    from guanlan.research.strokes import analyze_strokes

    prices = [7,6,7,8,9,10,9,8,7,6,7,8,9,11,10,9,8,7,8,9]
    rows = [dict(candle(p,i),confirmed=i+1) for i,p in enumerate(prices)]
    assert analyze_strokes(rows[:-1])["count"] == 2
    r = analyze_strokes(rows)
    assert r["zone"] == {"low":6,"high":10,"confirmed":20}
    assert r["recent"][-1]["end"] == 13
    assert r["candidate"]["day"] == 17
    # 新低替换末端候选，不回写此前笔和中枢。
    later = analyze_strokes(rows+[candle(5,20),candle(6,21),candle(7,22)])
    assert later["candidate"]["price"] == 5
    assert later["recent"] == r["recent"]
    assert later["zone"] == r["zone"]
    included = rows[:6]+[dict(candle(10),high=10,low=9)]+rows[6:]
    assert analyze_strokes(included)["recent"] == r["recent"]

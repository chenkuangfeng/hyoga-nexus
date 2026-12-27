"""独立指标边界、风险分配、预热与滚动统计，无外部行情依赖。"""

from math import inf, nextafter
from statistics import pstdev

import pytest
from guanlan.collection.indicators import technical
from guanlan.scoring.config import Rules
from guanlan.scoring.engine import step
from guanlan.scoring.model import (
    band,
    boll,
    cross,
    evaluate,
    kdj,
    ma,
    macd,
    risks,
    rsi,
    statistics,
    vol,
)
from pydantic import ValidationError

R = Rules()


def window():
    return [
        {
            "day": str(i),
            "opening": 100,
            "closing": 100,
            "low": 99,
            "high": 101,
            "volume": 100,
            "ma5": 100,
            "ma10": 100,
            "ma20": 100,
            "ma60": 100,
            "dif": 0,
            "dea": 0,
            "macd": 0,
            "rsi": 50,
            "k": 50,
            "d": 50,
            "j": 50,
            "boll_lower": 90,
            "boll_mid": 100,
            "boll_upper": 110,
            "V": 1,
        }
        for i in range(65)
    ]


@pytest.mark.parametrize(
    "level,below,at",
    [
        (30, 1, 3),
        (35, 3, 5),
        (45, 5, 8),
        (50, 8, 12),
        (55, 12, 15),
        (70, 15, 11),
        (80, 11, 6),
    ],
)
def test_rsi_edges(level, below, at):
    assert rsi([{"rsi": level}], R)[0]["rawScore"] == at
    assert rsi([{"rsi": nextafter(level, -inf)}], R)[0]["rawScore"] == below


@pytest.mark.parametrize(
    "p,score",
    [
        (-0.01, 0),
        (0, 2),
        (0.299, 2),
        (0.3, 5),
        (0.499, 5),
        (0.5, 8),
        (0.699, 8),
        (0.7, 10),
        (1, 10),
        (1.01, 7),
        (1.1, 7),
        (1.101, 4),
    ],
)
def test_boll_edges(p, score):
    row = {"closing": p, "boll_lower": 0, "boll_upper": 1, "boll_mid": 0.5}
    assert boll([row], R)[0]["rawScore"] == score
    row["boll_upper"] = 0
    assert boll([row], R)[0]["rawScore"] == 5


@pytest.mark.parametrize(
    "close,v,score",
    [
        (101, 0.99, 5),
        (101, 1, 8),
        (101, 1.499, 8),
        (101, 1.5, 10),
        (101, 2.999, 10),
        (101, 3, 6),
        (100, 3, 4),
        (99, 0.79, 5),
        (99, 0.8, 2),
        (99, 1.499, 2),
        (99, 1.5, 0),
    ],
)
def test_volume_edges(close, v, score):
    rows = window()
    rows[-1].update(closing=close, V=v)
    assert vol(rows, R)[0]["rawScore"] == score


@pytest.mark.parametrize(
    "value,points", [(0.3, 1), (0.4, 2), (0.5, 3), (0.6, 4), (0.7, 5)]
)
def test_volume_share(value, points):
    assert band("R", value, R.share_bounds, R.share_points)["rawScore"] == points
    assert (
        band("R", nextafter(value, -inf), R.share_bounds, R.share_points)["rawScore"]
        == points - 1
    )


@pytest.mark.parametrize("k,score", [(19.99, 0), (20, 1), (80, 1), (80.01, 0)])
def test_kdj_limits(k, score):
    rows = window()
    rows[-1]["k"] = k
    assert kdj(rows, R)[3]["rawScore"] == score


@pytest.mark.parametrize("left,right", [("k", "d"), ("dif", "dea")])
def test_cross_includes_today_and_requires_current_strength(left, right):
    for age in range(4):
        rows = window()
        for row in rows[-age - 1 :]:
            row[left] = row[right] + 1
        assert cross(rows, left, right, 3, 2)["matched"] == (age < 3)
        rows[-1][left] = rows[-1][right]
        assert not cross(rows, left, right, 3, 2)["matched"]


def test_independent_and_signed():
    rows = window()
    assert not any(i["matched"] for i in ma(rows, R) + macd(rows, R))
    rows[-2]["macd"] = -2
    rows[-1]["macd"] = -1
    assert macd(rows, R)[4]["rawScore"] == 3
    rows[-6]["ma60"] = 99
    assert sum(i["rawScore"] for i in ma(rows, R)) == 3


def test_maximum_minimum_and_rescaling():
    rows = window()
    for i, row in enumerate(rows[-10:]):
        row.update(volume=120 + i * 5, closing=100 + i * 0.2, ma60=95, ma20=97)
    rows[-1].update(
        volume=300,
        closing=102,
        high=103,
        low=101,
        opening=102,
        ma5=101,
        ma10=100,
        ma20=99,
        ma60=96,
        k=60,
        d=52,
        j=76,
        dif=1,
        dea=0.2,
        macd=1.6,
        rsi=60,
        boll_upper=103,
        boll_lower=97,
    )
    score = evaluate(rows, R)
    assert score["totalScore"] == score["baseScore"] == 100 and score["grade"] == "S"
    assert sum(i["score"] for i in score["scoreDetails"]) == 100
    assert score["scoreDetails"][13]["values"]["上涨 V"] == pytest.approx(300 / 150)
    rows = window()
    rows[-1].update(
        closing=90,
        opening=91,
        high=91,
        low=89,
        volume=200,
        k=10,
        d=20,
        j=-10,
        rsi=10,
        boll_lower=91,
    )
    score = evaluate(rows, R)
    assert (
        score["riskScore"] == 8 and score["totalScore"] == 0 and score["grade"] == "F"
    )
    weighted = Rules(
        weights={"ma": 0, "macd": 0, "vol": 0, "kdj": 0, "boll": 0, "rsi": 100},
        risk_cap=0,
    )
    assert evaluate(rows, weighted)["rsiScore"] == pytest.approx(100 / 15)


def test_risk_cap_and_nearest_peak():
    rows = window()
    rows[-1].update(opening=130, closing=130, low=129, high=150, volume=300, V=3, dif=2)
    rows[-2].update(closing=129, dif=3)
    rows[-3].update(closing=129, dif=1)
    risk, items = risks(rows, R)
    assert risk == 20
    assert [i["deduction"] for i in items] == [0, 6, 5, 5, 4, 0]
    assert items[-1]["values"]["前高日期"] == rows[-2]["day"]
    rows[-2]["dif"] = 2
    assert not any("顶背离" in i["reason"] for i in risks(rows, R)[1])
    rows[-2]["closing"] = 130
    rows[-2]["dif"] = 9
    assert not any("顶背离" in i["reason"] for i in risks(rows, R)[1])


@pytest.mark.parametrize(
    "fields,expected",
    [
        ({"closing": 108}, 0),
        ({"closing": 109}, 4),
        ({"closing": 120}, 4),
        ({"closing": 121}, 6),
        ({"closing": 125}, 6),
        ({"closing": 126}, 11),
        ({"V": 3}, 5),
        ({"V": 2.99}, 0),
        ({"closing": 102, "V": 3}, 5),
        ({"closing": 102.01, "V": 3}, 0),
        ({"closing": 99, "V": 3}, 0),
        ({"closing": 95, "V": 2}, 0),
        ({"closing": 94.99, "V": 2}, 8),
        ({"closing": 94, "V": 1.999}, 0),
        ({"high": 100, "low": 100}, 0),
        ({"high": 105, "low": 100}, 0),
        ({"high": 106, "low": 96}, 0),
        ({"high": 107, "low": 97}, 4),
    ],
)
def test_risk_bounds(fields, expected):
    rows = window()
    rows[-1].update(fields)
    assert risks(rows, R)[0] == expected


@pytest.mark.parametrize(
    "change,label",
    [
        (15, "快速走强"),
        (14, "持续走强"),
        (5, "持续走强"),
        (4, "震荡稳定"),
        (-4, "震荡稳定"),
        (-5, "持续走弱"),
        (-14, "持续走弱"),
        (-15, "快速走弱"),
    ],
)
def test_history(change, label):
    result = statistics([50] * 19 + [50 + change], R)
    assert result["trendLabel"] == label
    for n in (1, 3, 5, 10):
        assert result[f"scoreChange{n}d"] == change
    for n in (5, 10):
        assert result[f"scoreAvg{n}d"] == 50 + change / n
    assert result["scoreMax20d"] == max(50, 50 + change)
    assert result["scoreMin20d"] == min(50, 50 + change)
    assert all(v is None for v in statistics([None] * 19 + [50], R).values())


def test_preheat_and_abnormal_inputs():
    state = {}
    bars = window()
    for b in bars[:-1]:
        result = step(state, b, R)
        assert result["totalScore"] is None and result["status"] == "insufficient"
    assert step(state, bars[-1], R)["status"] == "ok"
    for extra in ({"volume": 0}, {"suspended": True}):
        assert step(state, bars[0] | extra, R)["status"] == "suspended"
    assert step(state, bars[1], R)["scoreChange1d"] == 0
    for extra in (
        {"adjust": "qfq"},
        {"high": 1},
        {"volume": None},
        {"closing": float("nan")},
    ):
        assert step(state, bars[1] | extra, R)["status"] == "missing"
    assert step(state, bars[2], R)["validDays"] == 1
    assert Rules(ma=(5, 10, 20, 100)).warmup == 105
    with pytest.raises(ValidationError):
        Rules(risk_cap=21)


def test_shared_kernel_population_and_no_lookahead():
    bars = window()
    for i, b in enumerate(bars):
        b.update(closing=100 + i, high=101 + i)
    got = list(technical(bars))
    assert got[:50] == list(technical(bars[:50]))
    assert got[-1]["boll_upper"] == pytest.approx(154.5 + 2 * pstdev(range(20)))
    assert got[32].get("dif") is None and got[33]["dif"] > 0
    assert got[-1]["rsi14"] == 100


@pytest.mark.parametrize(
    "cut,below,at",
    [
        (40, "F", "E"),
        (50, "E", "D"),
        (60, "D", "C"),
        (70, "C", "B"),
        (80, "B", "A"),
        (90, "A", "S"),
    ],
)
def test_grade_boundaries(cut, below, at):
    from guanlan.scoring.model import rating

    assert rating(cut, R)[0] == at
    assert rating(nextafter(cut, -inf), R)[0] == below


def test_decimal_price_at_exact_bias_threshold():
    bars = window()
    bars[-1].update(closing=10.8, ma5=10, ma20=10, high=10.8, low=10, opening=10.8)
    assert risks(bars, R)[0] == 0


@pytest.mark.parametrize(
    "price,condition",
    [(110, "0.7 ≤ P ≤ 1.0"), (112, "1.0 < P ≤ 1.1"), (113, "P > 1.1")],
)
def test_boll_upper_description(price, condition):
    rows = window()
    rows[-1]["closing"] = price
    assert boll(rows, R)[0]["condition"] == condition

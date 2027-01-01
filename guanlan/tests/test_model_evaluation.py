"""固定样本验证标签、实际收益、入选顺序和交易费用之间的边界。"""

import json

import numpy as np
import pandas as pd
import pytest
from guanlan.backtesting.dropout import orders
from guanlan.quant.configuration import Learning
from guanlan.quant.evaluation import diagnose
from guanlan.quant.evaluation_portfolio import evaluate_portfolio


def test_rank_before_settlement():
    scores = pd.DataFrame([np.arange(10)], index=["2026-03-01"])
    raw = scores / 100
    raw.iloc[0, -1] = np.nan
    report, daily = diagnose(
        scores,
        raw,
        raw,
        raw.sub(raw.mean(axis=1), axis=0),
        np.ones(scores.shape),
        1,
        False,
    )
    assert len(daily["2026-03-01"]) == 10
    top = report["baskets"][0]
    assert (top["count"], top["selected"]) == (4, 5)
    assert top["avg"] == pytest.approx(0.065)
    assert report["spreads"][1] is None
    assert report["rank_ic"] == pytest.approx(1)
    assert report["icir"] is None
    assert report["baskets"][2]["win"] is None
    json.dumps(report, allow_nan=False)


def test_probability_and_rolling():
    dates = pd.date_range("2026-03-01", periods=20).date
    scores = pd.DataFrame([[0, 0.5, 0.5, 1]] * 20, index=dates)
    raw = pd.DataFrame([[-0.05, -0.03, 0.01, 0.02]] * 20, index=dates)
    labels = (raw > 0).astype(float)
    report, _ = diagnose(
        scores,
        labels,
        raw,
        raw,
        np.broadcast_to(np.arange(1, 21)[:, None], scores.shape),
        1,
        True,
    )
    assert report["auc"] == pytest.approx(0.875)
    assert report["brier"] == pytest.approx(0.125)
    assert report["calibration"][-1]["observed"] == 1
    assert report["periods"][0]["rolling"] == pytest.approx(report["rank_ic"])
    assert [x["count"] for x in report["decay"]] == [20, 20, 40]
    report, _ = diagnose(
        scores, labels * 0, -raw.abs(), raw, np.ones(scores.shape), 1, True
    )
    assert report["auc"] is None


def test_costs_and_limits():
    dates = pd.date_range("2026-03-01", periods=4).date
    close = pd.DataFrame({"SH.600001": [10.0, 10.0, 9.0, 10.0]}, index=dates)
    fields = {"close": close, "open": close * 0 + 10}
    base = close > 0
    daily = {day: {"SH.600001": 1} for day in dates[:-1]}

    class Status:
        limit = 11

        def facts(self, *args, **kwargs):
            return [
                {"symbol": "SH.600001", "business_date": d, "up": self.limit, "down": 8}
                for d in dates
            ]

    db = Status()
    args = (db, (fields, fields, base), base, daily, np.ones(base.shape), Learning())
    result, identity = evaluate_portfolio(*args)
    assert result["benchmark"] == pytest.approx(0)
    assert result["net"] == pytest.approx(1 / 1.001 - 1)
    assert result["gross"] == pytest.approx(0)
    assert result["longest"] == 3
    assert result["drawdown"] == pytest.approx(1 - 0.9 / 1.001)
    json.dumps(result, allow_nan=False)
    db.limit = 10
    failed, other = evaluate_portfolio(*args)
    assert failed["blocked"] == 3 and "net" not in failed
    assert identity != other


def test_small_universe_keeps_scored_holdings():
    assert orders({"A", "B"}, {"A": 1, "B": 2}, 10, 2) == ([], [])
    assert orders({"A", "B"}, {"A": 1, "C": 2}, 10, 2) == (["B"], ["C"])

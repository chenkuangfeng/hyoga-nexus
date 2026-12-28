"""组合权重、行业冲突和协方差收缩的独立样本。"""

import numpy as np
import pytest
from guanlan.screening.optimization import (
    Limits,
    View,
    compare,
    hierarchy,
    parity,
    project,
    shrink,
)
from guanlan.screening.risk import metrics


def test_projection():
    limits = Limits(exposure=0.9, single=0.5, sector=0.55, aversion=3)
    groups = [[0, 1], [2, 3]]
    w = project(np.array([0.6, 0.5, 0.1, 0]), groups, limits)
    assert w == pytest.approx([0.325, 0.225, 0.225, 0.125])
    assert project(w, groups, limits) == pytest.approx(w)
    cov = np.diag([1.0, 4.0])
    assert parity(cov) == pytest.approx([2 / 3, 1 / 3])
    assert hierarchy(cov) == pytest.approx([0.8, 0.2])


def test_comparison():
    rng = np.random.default_rng(2026)
    data = rng.normal(0, 0.02, (120, 4))
    data[:, 1] = data[:, 0] + rng.normal(0, 0.002, 120)
    cov, alpha = shrink(data)
    x = data - data.mean(axis=0)
    s = x.T @ x / len(x)
    target = np.eye(4) * s.trace() / 4
    noise = sum(np.sum((np.outer(r, r) - s) ** 2) for r in x) / len(x) ** 2
    assert alpha == pytest.approx(min(1, noise / np.sum((s - target) ** 2)))
    assert cov == pytest.approx(target * alpha + s * (1 - alpha))
    symbols = [f"SH.60000{i}" for i in range(4)]
    sectors = ["甲", "甲", "乙", "乙"]
    limits = Limits(exposure=0.9, single=0.4, sector=0.55, aversion=3)
    result = compare(data, symbols, sectors, limits)
    assert len(result["rows"]) == 3
    limits.view = View(symbol=symbols[0], excess=0.01)
    result = metrics(
        np.vstack([np.ones(4), np.cumprod(1 + data, axis=0)]),
        limits=limits,
        symbols=symbols,
        sectors=sectors,
    )["comparison"]
    assert len(result["rows"]) == 4 and not result["errors"]
    for row in result["rows"]:
        w = np.array(row["weights"])
        assert w.sum() == pytest.approx(0.9)
        assert w.max() <= 0.400001 and w.min() >= 0
        assert max(w[:2].sum(), w[2:].sum()) <= 0.550001
        assert row["volatility"] == pytest.approx(np.sqrt(w @ cov @ w))
    assert compare(data, symbols, ["未知"] * 4, limits)["errors"]
    assert compare(data, symbols, ["甲"] * 4, limits)["errors"]
    assert compare(data * 0, symbols, sectors, limits)["errors"]

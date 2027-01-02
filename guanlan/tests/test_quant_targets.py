"""固定标签边界、三类树序列化及样本外信号回归。"""

import json

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.quant.batch import train
from guanlan.quant.configuration import Handler, Learning
from guanlan.quant.learner import export_model, fit, predict
from guanlan.quant.queue import tick
from guanlan.quant.signals import contract, generate
from guanlan.quant.targets import BINARY, CLASSIFIERS, MULTI, NAMES, RISK, outcomes
from guanlan.selection.store import Gap
from test_quant import sample_panel


def panel():
    close = pd.DataFrame(
        [[100] * 4, [101, 102, 100, 101], [103, 110, 98, 100], [80] * 4],
        columns=["SH.600000", "SH.600001", "SH.600002", "SH.600003"],
    )
    fields = {
        "close": close,
        "high": (close + 1).clip(lower=100),
        "low": (close - 1).clip(upper=100),
        "open": close * 0 + 100,
    }
    return fields, close > 0


def test_outcomes(monkeypatch):
    fields, base = panel()

    def first(kind, **opts):
        spec = Handler(target=kind, horizon=2, **opts)
        return outcomes(None, fields, base, spec)[2].iloc[0].to_numpy()

    np.testing.assert_array_equal(first("threshold", threshold_pct=3), [0, 1, 0, 0])
    np.testing.assert_array_equal(first("direction", neutral_pct=3), [0, 1, 0, 0])
    np.testing.assert_array_equal(first("outperform"), [1, 1, 0, 0])
    np.testing.assert_allclose(first("peak"), [0.04, 0.11, 0.01, 0.02])
    np.testing.assert_allclose(first("adverse"), [0, 0, -0.03, -0.01])
    np.testing.assert_allclose(first("percentile"), [0.75, 1, 0.25, 0.5])
    np.testing.assert_array_equal(first("topk", top_k=1), [0, 1, 0, 0])
    assert np.isnan(first("topk", top_k=4)).all()
    assert first("volatility")[0] == pytest.approx(
        -np.std([0.01, 103 / 101 - 1], ddof=1)
    )
    monkeypatch.setattr(
        "guanlan.quant.ranking.industries",
        lambda db, days: {
            day: {"600000": "a", "600001": "a", "600002": "b"} for day in days
        },
    )
    np.testing.assert_allclose(
        first("industry_excess"), [-0.035, 0.035, np.nan, np.nan]
    )
    fields["close"].iloc[1, 0] = np.nan
    for kind in NAMES:
        assert np.isnan(first(kind)[0]), kind


def test_barrier_order():
    f, base = panel()
    f["high"].iloc[1] = 150
    f["low"].iloc[1] = 50
    f["high"].iloc[2] = [110, 110, 110, 102]
    f["low"].iloc[2] = [95, 95, 99, 99]
    f["open"].iloc[2] = [109, 100, 100, 100]
    spec = Handler(target="barrier", horizon=2)
    y = outcomes(None, f, base, spec)[2]
    np.testing.assert_array_equal(y.iloc[0], [1, -1, 1, 0])
    assert y.iloc[-2:].isna().all().all()
    spec.scale_barriers = True
    assert outcomes(None, f, base, spec)[2].isna().all().all()


@pytest.mark.parametrize("kind", sorted(CLASSIFIERS))
def test_reject_ridge(kind):
    with pytest.raises(ValueError):
        Learning(target=kind, algorithm="Ridge")


@pytest.mark.parametrize("algorithm", ["CatBoost", "XGBoost", "LightGBM"])
def test_multiclass_roundtrip(algorithm):
    pytest.importorskip(algorithm.lower())
    spec = Learning(
        target="direction", algorithm=algorithm, features=["ROC5", "MA5"], trees=5
    )
    x = np.random.default_rng(1).normal(size=(120, 2))
    y = np.sign(x[:, 0]) * (abs(x[:, 0]) > 0.5)
    with pytest.raises(Gap):
        fit(x, abs(y), spec)
    model = fit(x, y, spec)
    payload, _, _ = export_model(model, spec)
    expected, probs = predict(model, x)
    scores, restored = predict(payload, x)
    assert probs.shape == (120, 3)
    np.testing.assert_allclose(probs, restored, atol=1e-6)
    np.testing.assert_allclose(scores, expected, atol=1e-6)
    np.testing.assert_allclose(scores, restored[:, 2] - restored[:, 0])


class Status:
    def facts(self, *args, **kwargs):
        return []


@pytest.mark.parametrize("kind", sorted(set(NAMES) - {"return", "up", "excess"}))
def test_batch_targets(kind, monkeypatch):
    pytest.importorskip("lightgbm")
    inputs = sample_panel(150)
    names = inputs[2].columns
    monkeypatch.setattr(
        "guanlan.quant.ranking.industries",
        lambda db, days: {d: {s[3:]: "A" for s in names} for d in days},
    )
    spec = Learning(
        target=kind,
        trees=5,
        features=["ROC5", "MA5"],
        threshold_pct=1,
        profit_pct=3,
        loss_pct=3,
        batch={"dataset_id": 1},
    )
    result = train(
        Status(),
        inputs,
        spec,
        {"rules": {"amount": 0, "include_bj": False}},
        lambda *_: None,
    )
    assert isinstance(result, tuple), result
    summary, artifact, history = result
    report = summary["evaluation"]
    assert report["target"] == kind and report["count"] > 0
    assert contract(artifact)["target"] == kind
    if kind in MULTI:
        assert 0 <= report["multi_brier"] <= 2
    if kind in BINARY:
        assert 0 <= report["brier"] <= 1
    if kind in RISK:
        assert summary["accuracy"] is None and report["mae_skill"] is not None
    if kind in {"topk", "percentile"}:
        assert report["hit_days"] > 0 and 0 <= report["hit_rate"] <= 1
    assert len(history) == len(names)
    json.dumps(result, allow_nan=False)


def test_direction_workflow(cfg, monkeypatch):
    pytest.importorskip("lightgbm")
    inputs = sample_panel()
    monkeypatch.setattr("guanlan.backtesting.data.panel", lambda *a: inputs)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        body = {
            "name": "方向",
            "rules": {},
            "days": 240,
            "end": str(inputs[2].index[-1]),
            "learning": {
                "features": ["ROC5", "MA5"],
                "target": "direction",
                "neutral_pct": 0.8,
            },
        }
        dataset = c.post("quant/datasets", json=body).json()["id"]
        preview = c.post(f"quant/datasets/{dataset}/preview").json()["id"]
        assert tick(cfg)
        stats = c.get(f"quant/runs/{preview}").json()["result"]["preview_summary"]
        assert stats["neutral_pct"] == 0.8 and stats["labels"] > 0
        model = {"name": "方向", "batch": {"dataset_id": dataset}, "trees": 5}
        assert (
            c.post(
                "quant/definitions", json={**model, "algorithm": "Ridge"}
            ).status_code
            == 422
        )
        job = c.post("quant/definitions?train=true", json=model).json()["id"]
        assert tick(cfg)
        report = c.get(f"quant/runs/{job}").json()["result"]
        assert report["evaluation"]["multi_brier"] >= 0
        assert c.post(f"quant/models/{job}/replay").json()["verified"]
        assert 0 < stats["joint"] <= stats["labels"]
        assert (
            c.get("quant/definitions").json()["runs"][0]["preference"]["rubric"][2][0]
            == "三分类预测"
        )
        assert c.post(f"quant/models/{job}/release?enabled=true").is_success
        with cfg.db() as db:
            data = generate(db, sample_panel(241), job)
            assert data["contract"]["neutral_pct"] == 0.8
            for row in data["values"].values():
                assert sum(row["probabilities"]) == pytest.approx(1)
                assert row["total"] == pytest.approx(
                    row["probabilities"][2] - row["probabilities"][0]
                )


def test_threshold_and_contract_boundaries():
    for kind in ("barrier", "volatility"):
        with pytest.raises(ValueError):
            Handler(target=kind, horizon=1)
    with pytest.raises(ValueError):
        Handler(target="barrier", scale_barriers=True, loss_pct=50)
    f, base = panel()
    f["open"] = f["open"].astype(float)
    f["open"].iloc[1, 0] = 10
    f["high"] = f["high"].astype(float)
    f["high"].iloc[2, 0] = 10.8
    f["open"].iloc[2, 0] = 10
    f["low"].iloc[2, 0] = 10
    spec = Learning(target="barrier", horizon=2)
    assert outcomes(None, f, base, spec)[2].iloc[0, 0] == 1

    def identity(**params):
        return contract({"learning": params, "universe": {}})

    assert identity(target="up") == {"target": "up", "horizon": 5, "universe": {}}
    assert identity(target="threshold", threshold_pct=2) != identity(
        target="threshold", threshold_pct=3
    )
    assert identity(target="return", threshold_pct=10) == identity(target="return")


def test_risk_and_rank_bounds():
    model = {"mean": [0], "scale": [1], "coef": [1], "bias": 0}
    x = np.array([[-1.2], [-0.2], [0.2], [1.2]])
    np.testing.assert_allclose(predict(model, x, "adverse")[0], [-1, -0.2, 0, 0])
    np.testing.assert_allclose(predict(model, x, "volatility")[0], [-1.2, -0.2, 0, 0])
    np.testing.assert_allclose(predict(model, x, "percentile")[0], [0, 0, 0.2, 1])


def test_barrier_scale_uses_only_prior_quotes():
    fields, _, base = sample_panel(80)
    spec = Handler(
        target="barrier", horizon=3, scale_barriers=True, profit_pct=3, loss_pct=3
    )
    y = outcomes(None, fields, base, spec)[2]
    assert y.iloc[30].notna().all()
    for series in fields.values():
        series.iloc[34:] *= 1.8
    pd.testing.assert_series_equal(
        y.iloc[30], outcomes(None, fields, base, spec)[2].iloc[30]
    )

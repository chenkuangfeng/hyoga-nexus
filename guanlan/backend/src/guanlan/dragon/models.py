"""日级时间切分，留出两天隔离重叠收益。模型仅在内存训练。"""

import logging

from .study import FEATURES


def predict(train: list, today: list) -> dict:
    """样本不足、缺库或训练失败时回退到近邻历史统计。"""
    fallback = {"name": "规则与近邻"}
    dates = sorted({r["day"] for r in train})
    if len(dates) < 65 or len(train) < 300:
        return {**fallback, "reason": "双模型至少需要 65 个样本日、300 条结算"}
    fit = [r for r in train if r["day"] < dates[-22]]
    calibration = [r for r in train if r["day"] >= dates[-20]]
    if (
        len(fit) < 150
        or len(calibration) < 40
        or any(len({r["profit"] > 0 for r in part}) < 2 for part in (fit, calibration))
    ):
        return {**fallback, "reason": "训练或校准集不足"}
    try:
        info, outputs = _fit(fit, calibration, today)
    except (ImportError, OSError):
        return {**fallback, "reason": "缺少 prediction 依赖或运行库"}
    except Exception:
        logging.getLogger(__name__).exception("龙虎榜模型训练失败")
        return {**fallback, "reason": "训练失败，检查后台日志"}
    for item, out in zip(today, outputs, strict=True):
        item.update(out)
    return info


def _fit(fit: list, calibration: list, today: list) -> tuple:
    """组合两棵树模型的概率，逻辑校准；收益和尾部风险独立估计。"""
    import catboost as cb
    import lightgbm as lgb
    import numpy as np
    from sklearn.linear_model import LogisticRegression

    def matrix(rows):
        return np.array([r["x"] for r in rows], dtype=float)

    x = matrix(fit)
    y = np.array([r["profit"] for r in fit])
    opts = {
        "n_estimators": 48,
        "max_depth": 4,
        "verbosity": -1,
        "n_jobs": 1,
        "random_state": 42,
    }
    first = lgb.LGBMClassifier(**opts).fit(x, y > 0).booster_
    second = cb.CatBoostClassifier(
        iterations=48,
        depth=4,
        thread_count=1,
        verbose=False,
        allow_writing_files=False,
        random_seed=42,
    ).fit(x, y > 0)

    def raw(a):
        return (
            (
                first.predict(a, num_threads=1)
                + second.predict_proba(a, thread_count=1)[:, 1]
            )
            / 2
        ).reshape(-1, 1)

    cal = LogisticRegression().fit(
        raw(matrix(calibration)), [r["profit"] > 0 for r in calibration]
    )
    z = matrix(today)
    win = cal.predict_proba(raw(z))[:, 1]
    gain = lgb.LGBMRegressor(**opts).fit(x, y).booster_.predict(z, num_threads=1)
    risk = (
        lgb.LGBMClassifier(**opts).fit(x, y <= -5).booster_.predict(z, num_threads=1)
        if len(set(y <= -5)) == 2
        else np.full(len(z), float(np.mean(y <= -5)))
    )
    contrib = first.predict(z, pred_contrib=True, num_threads=1)
    outputs = []
    for p, g, r, c in zip(win, gain, risk, contrib, strict=True):
        outputs.append(
            {
                "estimate": {
                    "win": round(float(p) * 100, 2),
                    "gain": round(float(g), 3),
                    "risk": round(float(r) * 100, 2),
                },
                "priority": float(g + 5 * (p - r)),
                "drivers": {
                    FEATURES[j]: round(float(c[j]), 4)
                    for j in np.argsort(-abs(c[:-1]))[:4]
                },
            }
        )
    return {
        "name": "LightGBM + CatBoost",
        "version": f"{lgb.__version__}/{cb.__version__}",
        "fit": len(fit),
        "through": fit[-1]["day"],
        "calibration": len(calibration),
    }, outputs

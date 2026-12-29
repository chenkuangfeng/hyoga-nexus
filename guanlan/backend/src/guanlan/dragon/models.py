"""日级时间切分，留出两天隔离重叠收益。模型仅在内存训练。"""

import logging

from .factors import NAMES
from .lab import diagnostics


def predict(train: list, today: list, omit: str = "") -> dict:
    """样本不足、缺库或训练失败时回退到近邻历史统计。"""
    fallback = {"name": "规则与近邻"}
    dates = sorted({r["day"] for r in train})
    if len(dates) < 65 or len(train) < 300:
        return {**fallback, "reason": "双模型至少需要 65 个样本日、300 条结算"}
    fit = [
        r
        for r in train
        if r["day"] < dates[-22] and r.get("exit", r["day"]) < dates[-20]
    ]
    calibration = [r for r in train if r["day"] >= dates[-20]]
    if (
        len(fit) < 150
        or len(calibration) < 40
        or any(len({r["profit"] > 0 for r in part}) < 2 for part in (fit, calibration))
    ):
        return {**fallback, "reason": "训练或校准集不足"}
    try:
        # 只从训练段选择有效列，校准段与验证段都不能参与调列。
        metrics, _ = diagnostics(fit)
        columns = [
            j
            for j, stat in enumerate(metrics)
            if stat["state"] not in ("常量", "覆盖不足", "方向反转", "衰减")
            and omit not in (stat["group"], stat["id"])
        ]
        if not columns:
            return {**fallback, "reason": "无满足覆盖及稳定性要求的因子"}
        info, outputs = _fit(fit, calibration, today, columns)
        info["training"] = {m["name"]: m["state"] for m in metrics}
    except (ImportError, OSError):
        return {**fallback, "reason": "缺少 prediction 依赖或运行库"}
    except Exception:
        logging.getLogger(__name__).exception("龙虎榜模型训练失败")
        return {**fallback, "reason": "训练失败，检查后台日志"}
    for item, out in zip(today, outputs, strict=True):
        item.update(out)
    return info


def _fit(fit: list, calibration: list, today: list, columns: list) -> tuple:
    """组合两棵树模型的概率，逻辑校准；收益和尾部风险独立估计。"""
    import catboost as cb
    import lightgbm as lgb
    import numpy as np
    from sklearn.linear_model import LogisticRegression

    def matrix(rows):
        return np.array([r["features"] for r in rows], dtype=float)[:, columns]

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
    single = first.predict(z, num_threads=1)
    cat = second.predict_proba(z, thread_count=1)[:, 1]
    importance = np.mean(
        abs(
            first.predict(matrix(calibration), pred_contrib=True, num_threads=1)[:, :-1]
        ),
        axis=0,
    )
    contrib = first.predict(z, pred_contrib=True, num_threads=1)
    outputs = []
    for p, g, r, c, one, two in zip(win, gain, risk, contrib, single, cat, strict=True):
        outputs.append(
            {
                "estimate": {
                    "win": round(float(p) * 100, 2),
                    "gain": round(float(g), 3),
                    "risk": round(float(r) * 100, 2),
                },
                "single": [float(one), float(two)],
                "priority": float(g + 5 * (p - r)),
                "drivers": {
                    NAMES[columns[j]]: round(float(c[j]), 4)
                    for j in np.argsort(-abs(c[:-1]))[:4]
                    if c[j] != 0
                },
            }
        )
    return {
        "name": "LightGBM + CatBoost",
        "version": f"{lgb.__version__}/{cb.__version__}",
        "columns": [NAMES[j] for j in columns],
        "importance": {
            NAMES[j]: round(float(w), 6)
            for j, w in zip(columns, importance, strict=True)
        },
        "fit": len(fit),
        "through": fit[-1]["day"],
        "calibration": len(calibration),
    }, outputs

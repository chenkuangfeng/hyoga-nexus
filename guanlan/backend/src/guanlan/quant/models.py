"""三类研究共用的时间边界、特征投影、学习器和预测适配。事件口径由调用方定义。"""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Task:
    """任务与算法分离。horizon 是进入独立验证前须清除的重叠标签天数。"""

    title: str
    horizon: int
    target: str
    algorithm: str


TASKS = {
    "dragon": Task("龙虎榜", 2, "盈利概率、收益及尾部风险", "LightGBM + CatBoost"),
    "market": Task("通用模型", 5, "同池等权超额收益", "LightGBM"),
    "personal": Task("个股修正", 5, "通用模型样本外残差", "Ridge"),
}


def training_days(days, start, task):
    """训练必须严格早于验证，剔除所有退出可能落入验证段的日期。"""
    return days[: max(0, start - TASKS[task].horizon)]


def project(values, columns=None):
    """统一二维投影。缺失保持 NaN，不将事件缺失或未预热填零。"""
    data = np.asarray(values, dtype=float)
    if data.ndim != 2 or np.isinf(data).any():
        raise ValueError("特征矩阵无效")
    return data if columns is None else data[:, columns]


def fit_model(x, y, *, algo="LightGBM", binary=False):
    """同一批次使用固定种子和单线程，避免多任务抢占本地资源。"""
    if len(x) != len(y) or not len(x) or not np.isfinite(y).all():
        raise ValueError("训练标签无效")
    if algo == "CatBoost":
        from catboost import CatBoostClassifier

        return CatBoostClassifier(
            iterations=48,
            depth=4,
            thread_count=1,
            verbose=False,
            allow_writing_files=False,
            random_seed=42,
        ).fit(x, y)
    if algo == "Ridge":
        from sklearn.linear_model import Ridge

        return Ridge(alpha=20.0).fit(x, y)
    if algo != "LightGBM":
        raise ValueError("未知学习器")
    from lightgbm import LGBMClassifier, LGBMRegressor

    learner = LGBMClassifier if binary else LGBMRegressor
    return (
        learner(n_estimators=48, max_depth=4, verbosity=-1, n_jobs=1, random_state=42)
        .fit(x, y)
        .booster_
    )


def infer(model, x):
    """分类返回正类概率，回归返回与标签相同单位的期望。"""
    if hasattr(model, "predict_proba"):
        return model.predict_proba(x, thread_count=1)[:, 1]
    if hasattr(model, "model_to_string"):
        return model.predict(x, num_threads=1)
    return model.predict(x)

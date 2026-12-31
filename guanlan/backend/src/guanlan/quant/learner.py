"""只存储文本树或线性系数，禁止加载外部可执行模型。"""

import numpy as np

from ..selection.store import Gap


def fit(x, y, spec):
    """归一化参数只从当折训练集估计。"""
    if spec.algorithm == "Ridge":
        from sklearn.linear_model import Ridge
        from sklearn.preprocessing import StandardScaler

        scale = StandardScaler().fit(x)
        model = Ridge(alpha=spec.alpha).fit(scale.transform(x), y)
        return {
            "mean": scale.mean_.tolist(),
            "scale": scale.scale_.tolist(),
            "coef": model.coef_.tolist(),
            "bias": float(model.intercept_),
        }
    from ..backtesting.estimators import fit_model

    if spec.target == "up" and np.unique(y).size < 2:
        raise Gap("训练段需要同时包含上涨和未上涨样本")
    return fit_model(
        x,
        y,
        binary=spec.target == "up",
        trees=spec.trees,
        depth=spec.depth,
        learning_rate=spec.learning_rate,
        num_leaves=spec.num_leaves,
    )


def score(model, x):
    """对内存训练产物或已核验的持久化参数推理。"""
    if isinstance(model, dict):
        return ((x - model["mean"]) / model["scale"]) @ model["coef"] + model["bias"]
    if isinstance(model, str):
        import lightgbm

        model = lightgbm.Booster(model_str=model)
    return model.predict(x, num_threads=1)

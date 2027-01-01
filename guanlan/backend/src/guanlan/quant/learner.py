"""只存储文本树或线性系数，禁止加载外部可执行模型。"""

from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from ..selection.store import Gap
from .targets import CLASSIFIERS, MULTI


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

    multi = spec.target in MULTI
    if spec.target in CLASSIFIERS and np.unique(y).size != (3 if multi else 2):
        raise Gap("训练段未覆盖目标的全部类别，请调整阈值或扩展样本")
    if multi:
        y = y + 1
    if spec.algorithm == "CatBoost":
        from catboost import CatBoostClassifier, CatBoostRegressor

        cls = CatBoostClassifier if spec.target in CLASSIFIERS else CatBoostRegressor
        return cls(
            iterations=spec.trees,
            learning_rate=spec.learning_rate,
            depth=spec.depth,
            thread_count=1,
            verbose=False,
            random_seed=42,
            allow_writing_files=False,
        ).fit(x, y)
    if spec.algorithm == "XGBoost":
        import xgboost as xgb

        return xgb.train(
            {
                **({"num_class": 3} if multi else {}),
                "objective": "multi:softprob"
                if multi
                else "binary:logistic"
                if spec.target in CLASSIFIERS
                else "reg:squarederror",
                "max_depth": spec.depth,
                "eta": spec.learning_rate,
                "nthread": 1,
                "seed": 42,
            },
            xgb.DMatrix(x, label=y, nthread=1),
            num_boost_round=spec.trees,
        )
    return fit_model(
        x,
        y,
        binary=spec.target in CLASSIFIERS,
        trees=spec.trees,
        depth=spec.depth,
        learning_rate=spec.learning_rate,
        num_leaves=spec.num_leaves,
    )


def _predict(model, x):
    """对内存训练产物或已核验的持久化参数推理。"""
    if isinstance(model, dict) and "cat" in model:
        from catboost import CatBoostClassifier, CatBoostRegressor

        cls = CatBoostClassifier if model["binary"] else CatBoostRegressor
        with TemporaryDirectory() as folder:
            path = Path(folder) / "model.json"
            path.write_text(model["cat"])
            model = cls().load_model(str(path), format="json")
    if isinstance(model, dict) and "xgb" in model:
        import xgboost as xgb

        booster = xgb.Booster(params={"nthread": 1})
        booster.load_model(bytearray(model["xgb"], "utf8"))
        model = booster
    if type(model).__module__.startswith("catboost"):
        if hasattr(model, "predict_proba"):
            probabilities = model.predict_proba(x, thread_count=1)
            return probabilities[:, 1] if probabilities.shape[1] == 2 else probabilities
        return model.predict(x, thread_count=1)
    if type(model).__module__.startswith("xgboost"):
        return model.inplace_predict(x)
    if isinstance(model, dict):
        return ((x - model["mean"]) / model["scale"]) @ model["coef"] + model["bias"]
    if isinstance(model, str):
        import lightgbm

        model = lightgbm.Booster(model_str=model)
    return model.predict(x, num_threads=1)


def predict(model, x, kind=None):
    """返回用于排名的标量和可选三类概率。三类顺序固定为负、中、正。"""
    values = np.asarray(_predict(model, x), dtype=float)
    if not np.isfinite(values).all():
        raise Gap("模型预测存在非有限值")
    if values.ndim == 2:
        if (
            values.shape[1] != 3
            or (values < 0).any()
            or (values > 1).any()
            or not np.allclose(values.sum(axis=1), 1)
        ):
            raise Gap("三分类概率无效")
        return values[:, 2] - values[:, 0], values
    # 线性模型可能外推到标签定义域之外。回测、评测和实盘信号共用约束。
    if kind == "percentile":
        values = values.clip(0, 1)
    elif kind == "adverse":
        values = values.clip(-1, 0)
    elif kind == "volatility":
        values = values.clip(max=0)
    elif kind == "peak":
        values = values.clip(min=0)
    return values, None


def score(model, x, kind=None):
    """统一返回每只证券的排序分数。"""
    return predict(model, x, kind)[0]


def export_model(model, spec):
    """仅持久化内部训练的 JSON、文本树或数值，返回载荷、版本和列重要性。"""
    if spec.algorithm == "CatBoost":
        import catboost

        with TemporaryDirectory() as folder:
            path = Path(folder) / "model.json"
            model.save_model(str(path), format="json")
            return (
                {"cat": path.read_text(), "binary": spec.target in CLASSIFIERS},
                catboost.__version__,
                model.feature_importances_,
            )
    if spec.algorithm == "XGBoost":
        import xgboost

        gains = model.get_score(importance_type="gain")
        return (
            {"xgb": model.save_raw(raw_format="json").decode()},
            xgboost.__version__,
            [gains.get(f"f{i}", 0) for i in range(len(spec.features))],
        )
    if spec.algorithm == "Ridge":
        return model, "ridge-v1", np.abs(model["coef"])
    import lightgbm

    return model.model_to_string(), lightgbm.__version__, model.feature_importance()

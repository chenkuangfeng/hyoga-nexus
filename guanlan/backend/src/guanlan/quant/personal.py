"""从单股历史量价直接预测五日超额收益，通用分仅作验证对照与回退。"""

from statistics import fmean

import numpy as np

from ..selection.store import Gap
from .factors import BASE
from .models import fit_model, infer, project, training_days
from .training import read_model

CONTRACT = "personal-excess-5-v2"


def train(rows):
    """按时间切分单股样本，隔离跨段标签，在非重叠窗口比较三种预测。"""
    if any(len(r) != 5 or len(r[4]) != len(BASE) for r in rows):
        raise Gap("缺少个股历史特征，请重新训练并启用通用模型")
    if len(rows) < 120:
        raise Gap(f"个股已结算 {len(rows)} 条，至少需要 120 条")
    split = int(0.7 * len(rows))
    development = training_days(rows, split, "personal")
    test = []
    for row in rows[split:]:
        if row[2] is not None and (not test or row[0] - test[-1][0] >= 5):
            test.append(row)
    if len(test) < 8:
        raise Gap("非重叠验证窗口不足 8 个")
    train_y = np.array([r[3] for r in development])
    model = fit_model(project([r[4] for r in development]), train_y)
    actual = np.array([r[3] for r in test])
    yhat = infer(model, project([r[4] for r in test]))
    baseline = np.abs(actual - np.array([r[2] for r in test]))
    errors = np.abs(actual - yhat)
    base = float(baseline.mean())
    constant = float(np.abs(actual - train_y.mean()).mean())
    error = float(errors.mean())
    improvement = baseline - errors
    segments = [float(np.mean(part)) for part in np.array_split(improvement, 2)]
    passed = error < min(base, constant) and min(segments) > 0
    result = {
        "task": "personal",
        "contract": CONTRACT,
        "count": len(rows),
        "test_count": len(test),
        "start": test[0][1],
        "base": base,
        "constant": constant,
        "error": error,
        "segments": segments,
        "passed": passed,
        "history": [
            {"day": r[1], "actual": r[3], "base": r[2], "total": float(score)}
            for r, score in zip(test, yhat, strict=True)
        ],
    }
    artifact = {
        "contract": CONTRACT,
        "features": list(BASE),
        "model": model.model_to_string(),
    }
    return result, artifact, {}


def fit_personal(db, parent, symbol):
    """只读取指定父版本及证券，不用今日模型回填训练历史。"""
    row = db.execute(
        "SELECT samples FROM quant_oos WHERE model_id=%s AND symbol=%s",
        (parent, symbol),
    ).fetchone()
    if not row:
        raise Gap("该证券没有已结算的历史样本")
    return train(row["samples"])


def apply(db, parent, values, features):
    """按代码匹配当日特征，单股失败保留通用分。"""
    import lightgbm as lgb

    for row in db.execute(
        "SELECT * FROM quant_model WHERE parent=%s AND scope=ANY(%s) AND active",
        (parent, list(values)),
    ):
        item = values[row["scope"]]
        try:
            params = read_model(row)
            if params["contract"] != CONTRACT or params["features"] != list(BASE):
                raise Gap("个股版本不兼容")
            model = lgb.Booster(model_str=params["model"])
            score = float(infer(model, project([features[row["scope"]]]))[0])
            if not np.isfinite(score):
                raise Gap("个股结果缺失")
            item.update(
                correction=score - item["base"],
                total=score,
                personal=row["id"],
            )
        except (Gap, ValueError, KeyError, TypeError, lgb.basic.LightGBMError):
            item["warning"] = "修正不可用，保留通用预测"


def profile(db, symbol):
    """以每日首次发布为样本，避免同日重跑导致同一证券重复计数。"""
    active = db.execute(
        "SELECT id,scope,through FROM quant_model WHERE active AND scope=ANY(%s)",
        (["market", symbol],),
    ).fetchall()
    latest = db.execute(
        """SELECT id,state,error,result FROM quant_experiment WHERE request->'params'->>'symbol'=%s
        AND request->'params'->>'kind'='personal' ORDER BY id DESC LIMIT 1""",
        (symbol,),
    ).fetchone()
    records = db.execute(
        """WITH first_run AS (
        SELECT DISTINCT ON(day) id,day,report FROM selection_run ORDER BY day,id)
        SELECT day,x AS item,report->'prediction'->'values'->%s AS prediction,
            o.returns->%s AS realized FROM first_run r
        CROSS JOIN LATERAL jsonb_array_elements(r.report->'pool') x
        LEFT JOIN selection_outcome o ON o.run_id=r.id AND o.horizon=5
        WHERE x->>'symbol'=%s ORDER BY day DESC LIMIT 250""",
        (symbol, symbol, symbol),
    ).fetchall()
    strategies = {}
    for name in ("放量突破", "缩量回调"):
        matching = [r for r in records if name in r["item"]["ranks"]]
        returns = [r["realized"] for r in matching if r["realized"] is not None]
        strategies[name] = {
            "count": len(matching),
            "settled": len(returns),
            "mean": fmean(returns) if returns else None,
            "win": fmean(x > 0 for x in returns) if returns else None,
        }
    return {
        "models": active,
        "latest": latest,
        "records": records,
        "strategies": strategies,
    }

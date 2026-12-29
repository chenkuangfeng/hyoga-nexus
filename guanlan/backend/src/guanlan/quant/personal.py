"""按证券验证历史预测偏差。只使用通用模型已结算的逐折未见样本。"""

from statistics import fmean

import numpy as np

from ..selection.store import Gap
from .models import fit_model, infer, project, training_days
from .training import read_model


def inputs(predictions):
    """只使用当时可见的通用预估及其幅度。"""
    return project([[v, abs(v)] for v in predictions])


def train(rows):
    """用保留的末段比较零修正、固定偏差与 Ridge。验收按非重叠交易日抽样。"""
    if len(rows) < 120:
        raise Gap(f"样本外已结算 {len(rows)} 条，个股修正至少需要 120 条")
    split = int(0.7 * len(rows))
    development = training_days(rows, split, "personal")
    test = []
    for row in rows[split:]:
        if not test or row[0] - test[-1][0] >= 5:
            test.append(row)
    if len(test) < 8:
        raise Gap("非重叠验证窗口不足 8 个")
    train_y = np.array([x[3] - x[2] for x in development])
    x = inputs(r[2] for r in development)
    center = x.mean(axis=0)
    std = x.std(axis=0).clip(0.0001)
    model = fit_model((x - center) / std, train_y, algo="Ridge")
    residual = np.array([x[3] - x[2] for x in test])
    z = (inputs(r[2] for r in test) - center) / std
    yhat = infer(model, z)
    base = float(np.abs(residual).mean())
    constant = float(np.abs(residual - train_y.mean()).mean())
    error = float(np.abs(residual - yhat).mean())
    improvement = np.abs(residual) - np.abs(residual - yhat)
    segments = [float(np.mean(part)) for part in np.array_split(improvement, 2)]
    passed = error < min(base, constant) and min(segments) > 0
    result = {
        "task": "personal",
        "count": len(rows),
        "test_count": len(test),
        "start": test[0][1],
        "base": base,
        "constant": constant,
        "error": error,
        "segments": segments,
        "passed": passed,
        "history": [
            {"day": r[1], "actual": r[3], "base": r[2], "total": r[2] + float(delta)}
            for r, delta in zip(test, yhat, strict=True)
        ],
    }
    artifact = {
        "contract": "ridge-v1",
        "center": center.tolist(),
        "scale": std.tolist(),
        "coef": model.coef_.tolist(),
        "intercept": float(model.intercept_),
    }
    return result, artifact, {}


def fit_personal(db, parent, symbol):
    """只读取指定父版本及证券，不用今日模型回填训练历史。"""
    row = db.execute(
        "SELECT samples FROM quant_oos WHERE model_id=%s AND symbol=%s",
        (parent, symbol),
    ).fetchone()
    if not row:
        raise Gap("该证券没有对应版本的通用模型样本外预测")
    return train(row["samples"])


def apply(db, parent, values):
    """单股修正损坏不得影响其余股票。未启用时沿用通用分。"""
    for row in db.execute(
        "SELECT * FROM quant_model WHERE parent=%s AND scope=ANY(%s) AND active",
        (parent, list(values)),
    ):
        item = values[row["scope"]]
        try:
            params = read_model(row)
            if params["contract"] != "ridge-v1":
                raise Gap("修正版本不兼容")
            z = (inputs([item["base"]])[0] - params["center"]) / params["scale"]
            correction = float(z @ params["coef"] + params["intercept"])
            if not np.isfinite(correction):
                raise Gap("修正结果缺失")
            item.update(
                correction=correction,
                total=item["base"] + correction,
                personal=row["id"],
            )
        except (Gap, ValueError, KeyError, TypeError):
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

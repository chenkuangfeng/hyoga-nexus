"""通用回归与发布。逐折只保留真实样本外预测，训练数据不可进入当折结算。"""

import hashlib
import json
from statistics import fmean

import numpy as np
import pandas as pd
from psycopg.types.json import Jsonb

from ..selection.engine import diversify
from ..selection.store import Gap
from .data import target
from .factors import BASE, compute
from .models import fit_model, infer, project, training_days
from .research import number, replay


def digest(value):
    """可序列化产物的版本指纹，拒绝非有限参数。"""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def features(fields):
    """训练和收盘推理都只使用过去 21 日可得的相同比例特征。"""
    return np.stack(
        [compute(key, fields).to_numpy(dtype=np.float32) for key in BASE], axis=-1
    )


def market(db, inputs, rules):
    """向前滚动三折，分别统计规则、全市场及候选模型的同池超额。"""
    import lightgbm

    f, _, eligible = inputs
    _, labels = target(f, eligible)
    x = features(f)
    y = labels.to_numpy()
    available = eligible.to_numpy() & np.isfinite(x).all(axis=2)
    good = np.isfinite(y) & available
    dates = list(labels.index)
    usable = np.flatnonzero(good.sum(axis=1) >= 30)
    if len(usable) < 60 or np.nanstd(y) < 1e-9:
        raise Gap("通用模型至少需要 60 个有效样本日、每日 30 只及非恒定标签")
    pools = replay(db, inputs, rules)
    predictions = np.full(y.shape, np.nan)
    folds = []
    for test in np.array_split(usable[len(usable) // 2 :], 3):
        train = training_days(usable, int(np.searchsorted(usable, test[0])), "market")
        ix, jx = np.nonzero(good[train])
        fit = fit_model(project(x[train[ix], jx]), y[train[ix], jx])
        ix, jx = np.nonzero(available[test])
        predictions[test[ix], jx] = infer(fit, project(x[test[ix], jx]))
        scores = pd.DataFrame(
            predictions[test], columns=labels.columns, index=labels.index[test]
        )
        segment = labels.iloc[test]
        corr = scores.rank(axis=1).corrwith(segment.rank(axis=1), axis=1)
        returns = {"rule": [], "model": [], "market": []}
        for d in scores.index:
            row = scores.loc[d].dropna()
            returns["market"].append(
                segment.loc[d, row.nlargest(rules.limit).index].mean()
            )
            pool = pools[d]
            if not pool or not all(r["symbol"] in row for r in pool):
                continue
            selected = [r["symbol"] for r in pool if not r["excluded"]]
            ordered = diversify(
                sorted([dict(r) for r in pool], key=lambda r: -row[r["symbol"]]), rules
            )
            predicted = [r["symbol"] for r in ordered if not r["excluded"]]
            if selected and predicted:
                returns["rule"].append(segment.loc[d, selected].mean())
                returns["model"].append(segment.loc[d, predicted].mean())
        folds.append(
            dict(
                start=str(dates[test[0]]),
                end=str(dates[test[-1]]),
                through=str(dates[train[-1]]),
                rank_ic=number(corr.mean()),
                signals=len(returns["rule"]),
                **{k: number(fmean(v)) if v else None for k, v in returns.items()},
            )
        )
    ix, jx = np.nonzero(good)
    model = fit_model(project(x[ix, jx]), y[ix, jx])
    artifact = {
        "model": model.model_to_string(),
        "features": list(BASE),
        "version": lightgbm.__version__,
        "contract": "excess-5-v1",
        "rules": rules.model_dump(exclude={"automatic"}),
    }
    # 冻结各股有效历史。早期没有样本外预测的日期只供个股拟合。
    history = {}
    for j, symbol in enumerate(labels.columns):
        ids = np.flatnonzero(good[:, j])
        if len(ids):
            history[symbol] = [
                [
                    int(i),
                    str(dates[i]),
                    number(predictions[i, j]),
                    float(y[i, j]),
                    x[i, j].tolist(),
                ]
                for i in ids
            ]
    passed = (
        all(s["rank_ic"] is not None for s in folds)
        and sum(s["rank_ic"] for s in folds) > 0
    )
    result = {
        "task": "market",
        "count": len(ix),
        "days": len(usable),
        "folds": folds,
        "passed": passed,
        "target": "T+1 开至 T+5 收 · 同池等权超额",
        "features": list(BASE),
        "importance": dict(
            zip(BASE, map(int, model.feature_importance()), strict=True)
        ),
    }
    return result, artifact, history


def install(db, job, scope, through, artifact, history, parent=None):
    """保存安全文本和数值，不使用反序列化可执行对象。不同证券的样本独立读取。"""
    db.execute(
        """INSERT INTO quant_model(id,scope,parent,through,artifact,digest)
        VALUES(%s,%s,%s,%s,%s,%s)""",
        (job, scope, parent, through, Jsonb(artifact), digest(artifact)),
    )
    if history:
        with db.cursor() as cur:
            cur.executemany(
                "INSERT INTO quant_oos VALUES(%s,%s,%s)",
                ((job, s, Jsonb(rows)) for s, rows in history.items()),
            )


def read_model(row):
    """只加载内部训练且清单一致的版本。"""
    artifact = row["artifact"]
    if digest(artifact) != row["digest"]:
        raise Gap("模型指纹不一致")
    return artifact

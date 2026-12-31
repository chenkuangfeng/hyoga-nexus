"""通用回归与发布。逐折只保留真实样本外预测，训练数据不可进入当折结算。"""

import hashlib
import json

import numpy as np
import pandas as pd
from psycopg.types.json import Jsonb

from ..backtesting.data import target
from ..backtesting.portfolio import number
from ..selection.store import Gap
from .configuration import Learning
from .factors import BASE, compute
from .learner import fit, score
from .segments import splits


def digest(value):
    """可序列化产物的版本指纹，拒绝非有限参数。"""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def features(fields, keys=BASE):
    """训练和收盘推理都只使用历史窗口可得的相同比例特征。"""
    shape = fields["close"].shape
    if np.prod(shape) * len(keys) > 200_000_000:
        raise Gap("特征矩阵过大，请缩短区间或减少特征")
    matrix = np.empty((*shape, len(keys)), dtype=np.float32)
    for index, key in enumerate(keys):
        matrix[:, :, index] = compute(key, fields).to_numpy(dtype=np.float32)
    return matrix


def market(db, inputs, rules, spec=None):
    """按交易日扩展训练窗口，隔离跨段标签。验证过程不读取选股候选。"""
    import lightgbm

    spec = spec or Learning()
    f, _, eligible = inputs
    raw, excess = target(f, eligible, spec.horizon)
    labels = excess if spec.target == "excess" else raw
    x = features(f, spec.features)
    y = labels.to_numpy()
    available = eligible.to_numpy() & np.isfinite(x).all(axis=2)
    good = np.isfinite(y) & available
    dates = list(labels.index)
    usable = np.flatnonzero(good.sum(axis=1) >= 30)
    if len(usable) < 60 or np.std(y[good]) < 1e-9:
        raise Gap("训练至少需要 60 个有效样本日、每日 30 只及非恒定标签")
    outcome = (y > 0).astype(float) if spec.target == "up" else y
    predictions = np.full(y.shape, np.nan)
    folds = []
    if spec.segments:
        start, end = spec.segments.train[0], spec.segments.test[1]
        if start < dates[0] or end > dates[-1]:
            raise Gap("训练与测试日期必须在历史数据范围内")
        good &= np.array([start <= d <= end for d in dates])[:, None]
        good &= np.array(
            [
                i + spec.horizon < len(dates) and dates[i + spec.horizon] <= end
                for i in range(len(dates))
            ]
        )[:, None]
        usable = np.flatnonzero(good.sum(axis=1) >= 30)
        if len(usable) < 60:
            raise Gap("指定区间内不足 60 个有效样本日")
    good[good.sum(axis=1) < 30] = False
    for segment_name, train, test in splits(usable, dates, spec):
        ix, jx = np.nonzero(good[train])
        model = fit(x[train[ix], jx], outcome[train[ix], jx], spec)
        ix, jx = np.nonzero(available[test])
        predictions[test[ix], jx] = score(model, x[test[ix], jx])
        scores = pd.DataFrame(
            predictions[test], index=labels.index[test], columns=labels.columns
        )
        segment = labels.iloc[test]
        common = scores.notna() & segment.notna()
        corr = (
            scores.where(common)
            .rank(axis=1)
            .corrwith(segment.where(common).rank(axis=1), axis=1)
        )
        returns = [
            segment.loc[d, row.nlargest(rules.limit).dropna().index].mean()
            for d, row in scores.iterrows()
        ]
        folds.append(
            {
                "segment": segment_name,
                "start": str(dates[test[0]]),
                "end": str(dates[test[-1]]),
                "through": str(dates[train[-1]]),
                "rank_ic": number(corr.mean()),
                "signals": len(test),
                "market": number(pd.Series(returns).mean()),
            }
        )
        if segment_name == "valid":
            predictions[test] = np.nan
    ix, jx = np.nonzero(good)
    model = fit(x[ix, jx], outcome[ix, jx], spec)
    linear = isinstance(model, dict)
    importance = np.abs(model["coef"]) if linear else model.feature_importance()
    artifact = {
        "model": model if linear else model.model_to_string(),
        "features": spec.features,
        "version": lightgbm.__version__ if not linear else "ridge-v1",
        "contract": "signal-v1",
        "learning": spec.model_dump(mode="json"),
        "universe": {"include_bj": rules.include_bj, "amount": rules.amount},
    }
    personal = (
        spec.features == list(BASE) and spec.horizon == 5 and spec.target == "excess"
    )
    # 冻结各股有效历史。早期没有样本外预测的日期只供个股拟合。
    history = {}
    for j, symbol in enumerate(labels.columns):
        ids = np.flatnonzero(good[:, j] | np.isfinite(predictions[:, j]))
        if len(ids):
            history[symbol] = [
                [
                    int(i),
                    str(dates[i]),
                    number(predictions[i, j]),
                    number(y[i, j]),
                    x[i, j].tolist() if personal else [],
                ]
                for i in ids
                if personal or np.isfinite(predictions[i, j])
            ]
    passed = (
        all(s["rank_ic"] is not None for s in folds)
        and sum(s["rank_ic"] for s in folds) > 0
        and (not spec.segments or folds[-1]["rank_ic"] > 0)
    )
    result = {
        "task": "market",
        "count": len(ix),
        "days": len(usable),
        "folds": folds,
        "passed": passed,
        "target": f"T+1 开至 T+{spec.horizon} 收 · "
        + {"up": "上涨概率", "return": "收益", "excess": "同池等权超额"}[spec.target],
        "features": spec.features,
        "importance": dict(zip(spec.features, map(float, importance), strict=True)),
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

"""通用回归与发布。逐折只保留真实样本外预测，训练数据不可进入当折结算。"""

import hashlib
import json

import numpy as np
import pandas as pd
from psycopg.types.json import Jsonb

from ..backtesting.portfolio import number
from ..selection.store import Gap
from .configuration import Learning
from .factors import BASE, compute
from .learner import export_model, fit, score
from .segments import splits
from .targets import NAMES, outcomes


def digest(value):
    """可序列化产物的版本指纹，拒绝非有限参数。"""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def features(fields, keys=BASE, *, spec=None, eligible=None, db=None):
    """训练和收盘推理都只使用历史窗口可得的相同比例特征。"""
    shape = fields["close"].shape
    if np.prod(shape) * len(keys) > 200_000_000:
        raise Gap("特征矩阵过大，请缩短区间或减少特征")
    matrix = np.empty((*shape, len(keys)), dtype=np.float32)
    for index, values in enumerate(feature_columns(fields, keys, spec, eligible, db)):
        matrix[:, :, index] = values
    return matrix


def feature_columns(fields, keys, spec, eligible, db):
    """逐列共享训练预处理口径，诊断只需累积有效掩码，无须同时分配所有列。"""
    from .research import transform

    sectors = None
    if spec and spec.transform == "行业中性":
        from .ranking import industries

        sectors = industries(db, eligible.index)
    from .library import ALIASES

    requested = set(keys)
    shared = {
        target
        for alias, target in ALIASES.items()
        if alias in requested and target in requested
    }
    cache = {}
    for key in keys:
        primary = ALIASES.get(key, key)
        if primary in cache:
            yield cache[primary]
            continue
        values = compute(primary, fields)
        if spec and (spec.transform != "原始" or spec.missing != "剔除"):
            values = transform(values.where(eligible), fields, spec.transform, sectors)
            if spec.missing == "截面中位数":
                values = values.T.fillna(values.median(axis=1)).T
        column = values.to_numpy(dtype=np.float32)
        if primary in shared:
            cache[primary] = column
        yield column


def market(db, inputs, rules, spec=None):
    """按交易日扩展训练窗口，隔离跨段标签。验证过程不读取选股候选。"""

    spec = spec or Learning()
    f, _, eligible = inputs
    raw, _, labels = outcomes(db, f, eligible, spec)
    x = features(f, spec.features, spec=spec, eligible=eligible, db=db)
    y = labels.to_numpy()
    available = eligible.to_numpy() & np.isfinite(x).all(axis=2)
    good = np.isfinite(y) & available
    dates = list(labels.index)
    usable = np.flatnonzero(available.sum(axis=1) >= 30)
    usable = usable[usable + spec.horizon < len(dates)]
    if len(usable) < 60 or not good.any() or np.std(y[good]) < 1e-9:
        raise Gap("训练至少需要 60 个有效样本日、每日 30 只及非恒定标签")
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
        usable = np.flatnonzero(available.sum(axis=1) >= 30)
        usable = np.array(
            [
                i
                for i in usable
                if i + spec.horizon < len(dates)
                and start <= dates[i]
                and dates[i + spec.horizon] <= end
            ],
            dtype=int,
        )
        if len(usable) < 60:
            raise Gap("指定区间内不足 60 个有效样本日")
    good[good.sum(axis=1) < 30] = False
    for segment_name, train, test in splits(usable, dates, spec):
        ix, jx = np.nonzero(good[train])
        if not len(ix):
            raise Gap("当前训练段缺少已到期标签")
        model = fit(x[train[ix], jx], y[train[ix], jx], spec)
        ix, jx = np.nonzero(available[test])
        predictions[test[ix], jx] = score(model, x[test[ix], jx], spec.target)
        scores = pd.DataFrame(
            predictions[test], index=labels.index[test], columns=labels.columns
        )
        segment = (raw if spec.target == "up" else labels).iloc[test]
        common = scores.notna() & segment.notna()
        common.loc[common.sum(axis=1) < 30] = False
        corr = (
            scores.where(common)
            .rank(axis=1)
            .corrwith(segment.where(common).rank(axis=1), axis=1)
        )
        # 旧版同池超额报告沿用超额口径，其余目标展示真实价格收益。
        realized = labels if spec.target == "excess" else raw
        returns = [
            realized.loc[d, row.nlargest(rules.limit).dropna().index].mean()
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
    model = fit(x[ix, jx], y[ix, jx], spec)
    payload, version, importance = export_model(model, spec)
    artifact = {
        "model": payload,
        "features": spec.features,
        "version": version,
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
        "target": f"T+1 开至 T+{spec.horizon} 收 · " + NAMES[spec.target],
        "features": spec.features,
        "importance": dict(zip(spec.features, map(float, importance), strict=True)),
    }
    from .snapshots import freeze

    artifact = freeze(
        artifact, result, x, y, eligible, predictions, usable=usable, good=good
    )
    return result, artifact, history


def install(db, job, scope, through, artifact, history, parent=None):
    """保存安全文本和数值，不使用反序列化可执行对象。不同证券的样本独立读取。"""
    if "manifest" in artifact:
        from .snapshots import prediction_digest

        artifact["manifest"].update(
            through=str(through),
            history={s: prediction_digest(rows) for s, rows in history.items()},
        )
    db.execute(
        """INSERT INTO quant_model(id,scope,parent,through,artifact,digest)
        VALUES(%s,%s,%s,%s,%s,%s)""",
        (job, scope, parent, through, Jsonb(artifact), digest(artifact)),
    )
    if getattr(artifact, "blocks", None):
        with db.cursor() as cur:
            cur.executemany(
                "INSERT INTO quant_input_block VALUES(%s,%s,%s)",
                ((job, i, b) for i, b in enumerate(artifact.blocks)),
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
    if "manifest" in artifact and not (
        artifact["manifest"]["features"]
        == artifact["features"]
        == artifact["learning"]["features"]
    ):
        raise Gap("模型特征顺序不一致")
    if (
        "manifest" in artifact
        and str(row["through"]) != artifact["manifest"]["through"]
    ):
        raise Gap("模型截止日与训练清单不一致")
    return artifact

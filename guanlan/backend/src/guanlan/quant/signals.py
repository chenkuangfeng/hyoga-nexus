"""从冻结版本推理；历史回测只使用前推验证预测，成交约束由回测引擎统一执行。"""

from datetime import date

import numpy as np

from ..selection.store import Gap
from .configuration import Learning
from .learner import predict
from .snapshots import verified_history
from .targets import RISK, options
from .training import features, read_model


def contract(artifact):
    """场景允许特征和算法迭代，锁定股票池、周期与单位。"""
    spec = Learning(**artifact["learning"])
    return {
        **(
            {
                "dataset_id": spec.batch.dataset_id,
                "mode": spec.batch.mode,
            }
            if spec.batch
            else {}
        ),
        "target": spec.target,
        **options(spec),
        "horizon": spec.horizon,
        "universe": artifact["universe"],
    }


def _values(model, x, symbols, spec):
    """风险的展示值为非负幅度，策略仍用越高越好的分数。"""
    scores, probs = predict(model, x, spec.target)
    if not np.isfinite(scores).all():
        raise Gap("预测结果无效")
    return {
        symbol: {
            "base": float(v),
            "total": float(v),
            **({"probabilities": probs[k].tolist()} if probs is not None else {}),
            **({"risk": max(0.0, -float(v))} if spec.target in RISK else {}),
        }
        for k, (symbol, v) in enumerate(zip(symbols, scores, strict=True))
    }


def generate(db, inputs, version):
    """取最后完整交易日截面，记录基础预测和可用的个股预测。"""
    from .personal import apply

    row = db.execute(
        "SELECT * FROM quant_model WHERE id=%s AND active", (version,)
    ).fetchone()
    if not row:
        raise Gap("模型已停用，请重新选择")
    artifact = read_model(row)
    from .snapshots import code_version

    if artifact.get("manifest", {}).get("code") != code_version():
        raise Gap("量化代码版本已变化，请重新训练并审核")
    fields, _, eligible = inputs
    day = eligible.index[-1]
    max_age = artifact["learning"]["max_age"]
    if max_age and (day - row["through"]).days > max_age:
        raise Gap("模型已超过有效天数，请重新训练并审核")
    if day <= row["through"]:
        raise Gap("信号日必须晚于训练截止日")
    spec = Learning(**artifact["learning"])
    if spec.batch:
        from .batch import base_pool, partitions

        eligible = base_pool(db, inputs, spec.batch.pool)
    x = features(
        fields,
        artifact["features"],
        spec=Learning(**artifact["learning"]),
        eligible=eligible,
        db=db,
    )[-1]
    mask = eligible.iloc[-1].to_numpy() & np.isfinite(x).all(axis=1)
    if not mask.any():
        raise Gap("没有符合条件且特征完整的证券")
    symbols = eligible.columns[mask]
    if spec.batch:
        values = {}
        for key, _, idx in partitions(db, eligible.iloc[-1:], spec.batch):
            if key not in artifact["groups"]:
                continue
            idx = idx[mask[idx]]
            if not len(idx):
                continue
            group = _values(
                artifact["groups"][key], x[idx], eligible.columns[idx], spec
            )
            values.update(
                {symbol: {**value, "group": key} for symbol, value in group.items()}
            )
        if not values:
            raise Gap("当前范围无可用分组预测")
        return {
            "day": str(day),
            "version": version,
            "values": values,
            "contract": contract(artifact),
        }
    values = _values(artifact["model"], x[mask], symbols, spec)
    apply(db, version, values, dict(zip(symbols, x[mask], strict=True)))
    return {
        "day": str(day),
        "version": version,
        "values": values,
        "contract": contract(artifact),
    }


def simulate(db, inputs, version, limit, request):
    """按当日预测排名生成组合，缺少未来收益时仍保留该股票。"""
    from ..backtesting.dropout import backtest

    row = db.execute("SELECT * FROM quant_model WHERE id=%s", (version,)).fetchone()
    daily = {}
    for rec in verified_history(db, row):
        for sample in rec["samples"]:
            if sample[2] is not None:
                daily.setdefault(date.fromisoformat(sample[1]), []).append(
                    (sample[2], rec["symbol"])
                )
    if not daily or not set(daily) <= set(inputs[2].index):
        raise Gap("缺少匹配的样本外交易日")
    scores = {d: {symbol: value for value, symbol in rows} for d, rows in daily.items()}
    return {
        "version": version,
        "horizon": 1,
        "metric": backtest(db, inputs, scores, request, limit),
    }

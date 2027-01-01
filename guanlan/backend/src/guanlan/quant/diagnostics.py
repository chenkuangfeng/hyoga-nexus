"""训练前检查原始因子，逐列统计，相关矩阵只保留有界样本。"""

import hashlib

import numpy as np
import pandas as pd

from ..backtesting.portfolio import number
from ..selection.store import Gap
from .factors import compute


def diagnose(inputs, spec, db=None, preview=False):
    """按交易日先截断再求值，预热保留历史，训练段尾部隔离标签周期。"""
    fields, _, eligible = inputs
    dates = eligible.index
    minimum = 1 if preview else 30
    window = "固定训练段"
    if spec.segments:
        start, end = spec.segments.train
        if start < dates[0] or end > dates[-1]:
            raise Gap("训练区间超出历史数据范围")
        idx = np.flatnonzero((dates >= start) & (dates <= end))
    else:
        # 滚动训练按共同有效日划分。只用可用性定位首折边界，统计和预览在截断后另算。
        from .training import feature_columns

        available = eligible.to_numpy(dtype=bool, copy=True)
        if (available.sum(axis=1) >= minimum).sum() >= 60:
            for column in feature_columns(fields, spec.features, spec, eligible, db):
                available &= np.isfinite(column)
        usable = np.flatnonzero(available.sum(axis=1) >= minimum)
        usable = usable[usable + spec.horizon < len(dates)]
        if len(usable) >= 60:
            window = "滚动首折训练段"
            idx = np.arange(usable[len(usable) * spec.train_pct // 100])
        else:
            # 缺失严重的列可能使训练无法分折，仍提供初始时间范围的质量检查。
            window = "有效日不足 60，按初始训练比例预检"
            idx = np.arange(max(0, len(dates) - spec.horizon) * spec.train_pct // 100)
    idx = idx[: -spec.horizon]
    if not len(idx):
        raise Gap("隔离预测周期后没有训练日")
    pool = eligible.iloc[idx]
    mask = pool.to_numpy(dtype=bool)
    size = int(mask.sum())
    if not size:
        raise Gap("训练段没有符合股票池条件的观测")
    history = {
        k: v.iloc[: idx[-1] + 1]
        for k, v in fields.items()
        if isinstance(v, pd.DataFrame)
    }
    sample = np.linspace(0, size - 1, min(size, 4096), dtype=int)
    rows = []
    cols = {}
    from .library import ALIASES, WARNINGS

    seen = {}
    last = np.argwhere(mask)[-3:]
    for key in spec.features:
        values = compute(key, history).iloc[idx].to_numpy(dtype=float)[mask]
        cols[key] = values[sample]
        valid = values[np.isfinite(values)]
        ratio = len(valid) / size
        digest = hashlib.sha256(values.tobytes()).digest()
        flags = [WARNINGS[key]] if key in WARNINGS else []
        if ALIASES.get(key) in spec.features:
            flags.append("别名 " + ALIASES[key])
        if ratio < 0.8:
            flags.append("缺失超过20%")
        if len(valid) and valid.min() == valid.max():
            flags.append("常量")
        if digest in seen:
            flags.append("重复 " + seen[digest])
        seen.setdefault(digest, key)
        if preview and len(valid):
            stats = [number(v) for v in np.percentile(valid, [5, 50, 95])]
        else:
            stats = []
        rows.append(
            {
                "key": key,
                "coverage": ratio,
                "flags": flags,
                **({"quantiles": stats} if preview else {}),
                "preview": [number(v) for v in values[-3:]],
            }
        )
    corr = pd.DataFrame(cols).corr(min_periods=3).round(5)
    for row in rows:
        other = corr[row["key"]].drop(row["key"]).abs().dropna()
        if len(other):
            row.update(peer=other.idxmax(), maximum=float(other.max()))
            if other.max() >= 0.95:
                row["flags"].append("高度相关")
    summary = {}
    if preview:
        from .targets import options, outcomes

        labels = outcomes(db, fields, eligible, spec)[2].iloc[idx].to_numpy()[mask]
        labels = labels[np.isfinite(labels)]
        if spec.target in {"adverse", "volatility"}:
            labels = -labels
        summary = {
            "preview_summary": {
                "stocks": int(pool.any().sum()),
                "days": len(idx),
                "target": spec.target,
                **options(spec),
                "horizon": spec.horizon,
                "labels": len(labels),
                "distribution": [number(v) for v in np.percentile(labels, [5, 50, 95])]
                if len(labels)
                else [],
                "positive": number((labels > 0).mean()) if len(labels) else None,
                "flagged": sum(bool(r["flags"]) for r in rows),
                "coverage": number(np.mean([r["coverage"] for r in rows])),
            }
        }
    if preview:
        from .coverage import measure

        summary["inputs"] = measure(spec, fields, pool, db)
    return {
        **summary,
        "start": str(pool.index[0]),
        "end": str(pool.index[-1]),
        "window": window,
        "observations": size,
        "sample": len(sample),
        "memory": eligible.size * len(rows) * 4,
        "rows": rows,
        "labels": [f"{pool.index[i]} {pool.columns[j]}" for i, j in last],
        "matrix": [[number(v) for v in line] for line in corr.to_numpy()],
    }

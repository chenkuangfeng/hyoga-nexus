"""因子对比、独立末段检验、等权秩组合消融和近期失效检查。"""

import numpy as np

from ..backtesting.data import target
from ..backtesting.portfolio import number
from ..selection.store import Gap
from .factors import compute
from .library import ALIASES, WARNINGS


def daily(values, labels):
    """逐日同池秩相关；少于三十个配对样本、无截面差异时不记零。"""
    valid = values.notna() & labels.notna()
    a = values.where(valid).rank(axis=1, pct=True)
    b = labels.where(valid).rank(axis=1, pct=True)
    good = valid.sum(axis=1) >= 30
    return a.corrwith(b, axis=1).where(good), a.where(good, axis=0)


def summarize(key, x, y, pool):
    ic, ranks = daily(x, y)
    top = ranks > 0.8
    change = (top & ~top.shift(fill_value=False)).sum(axis=1) / top.sum(axis=1).replace(
        0, np.nan
    )
    layers = [
        number(y.where((ranks > i / 5) & (ranks <= (i + 1) / 5)).mean(axis=1).mean())
        for i in range(5)
    ]
    sd = ic.std()
    return {
        "key": key,
        "n": int(ic.count()),
        "coverage": number(x.notna().sum().sum() / max(1, pool.sum().sum())),
        "ic": number(ic.mean()),
        "icir": number(ic.mean() / sd) if sd > 0 else None,
        "positive": number((ic.dropna() > 0).mean()),
        "turnover": number(change.where(ic.shift().notna() & ic.notna()).mean()),
        "layers": layers,
        "spread": number(layers[-1] - layers[0])
        if None not in (layers[0], layers[-1])
        else None,
    }


def analyze(inputs, req):
    """开发段排序仅使用开发期已结算标签；消融固定完整组合的共同样本和方向。"""
    fields, _, pool = inputs
    keys = req.learning.features
    if pool.size * len(keys) > 32_000_000:
        raise Gap("对比矩阵过大，请缩短区间或减少候选")
    h = req.horizon
    split = len(pool) * 7 // 10 if req.kind != "monitor" else len(pool) - h - 20
    if split - h < 20 or len(pool) - split - h < 5:
        raise Gap("预测周期过长，请延长研究区间")
    train = slice(0, split - h)
    test = slice(split, len(pool) - h)
    y = target(fields, pool, h)[0]
    rows = []
    candidates = {}
    cache = {}
    for key in keys:
        primary = ALIASES.get(key, key)
        if primary not in cache:
            cache[primary] = compute(primary, fields).where(pool)
        x = cache[primary]
        dev = summarize(key, x.iloc[train], y.iloc[train], pool.iloc[train])
        hold = summarize(key, x.iloc[test], y.iloc[test], pool.iloc[test])
        a, b = dev["ic"], hold["ic"]
        status = (
            "样本不足"
            if dev["n"] < 10 or hold["n"] < 5
            else "方向反转"
            if a * b < 0
            else "减弱"
            if abs(b) < abs(a) * 0.5
            else "未触发"
        )
        row = {
            "key": key,
            "development": dev,
            "holdout": hold,
            "status": status,
            "alias": ALIASES.get(key),
            "warning": WARNINGS.get(key),
        }
        if a is not None and dev["n"] >= 10 and primary not in candidates:
            candidates[primary] = (key, 1 if a >= 0 else -1)
        rows.append(row)
    if not any(r["development"]["n"] or r["holdout"]["n"] for r in rows):
        raise Gap("缺少有效截面，需同日不少于30只证券且因子存在差异")
    # 只以开发段决定方向和排序，留出段不参与候选替换。
    rows.sort(
        key=lambda r: (
            abs(r["development"]["ic"] or 0) if r["development"]["n"] >= 10 else -1
        ),
        reverse=True,
    )
    summary = {
        "tried": len(keys),
        "boundary": str(pool.index[split]),
        "through": str(pool.index[-1]),
        "horizon": h,
        "rows": rows,
    }
    if req.set_id and req.recipe:
        # 版本权重在提交前已确定，保留用户方向，与开发段定向的候选消融单独报告。
        weights = {w.field: w.weight for w in req.recipe.weights}
        score = sum(
            cache[ALIASES.get(key, key)].iloc[test].rank(axis=1, pct=True)
            * weights.get(key, 1)
            for key in keys
        )
        summary["weighted"] = summarize(
            req.recipe.name, score, y.iloc[test], pool.iloc[test]
        )
    if req.kind == "mine" and len(candidates) > 1:
        sample = y.iloc[test]
        common = sample.notna()
        for k in candidates:
            common &= cache[k].iloc[test].notna()
        ranks = {
            label: cache[k].iloc[test].where(common).rank(axis=1, pct=True) * sign
            for k, (label, sign) in candidates.items()
        }
        score = sum(ranks.values())
        base = number(daily(score, sample)[0].mean())
        summary["combination"] = base
        for row in rows:
            if row["key"] in ranks:
                other = number(daily(score - ranks[row["key"]], sample)[0].mean())
                row["removed"] = other
                row["increment"] = (
                    number(base - other) if None not in (base, other) else None
                )
    return summary

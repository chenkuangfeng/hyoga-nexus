"""用同一套当日规则做历史实验。各次实验锁定末段，不在末段搜索参数。"""

import numpy as np

from ..backtesting.data import target
from ..backtesting.portfolio import number
from ..selection.store import Gap
from .factors import compute


def transform(x, fields, method, sectors=None):
    """逐日截面处理，共用于因子检验、模型训练及盘后推理。"""
    if method == "MAD":
        center = x.median(axis=1)
        radius = x.sub(center, axis=0).abs().median(axis=1) * 4.4478
        x = x.clip(center - radius, center + radius, axis=0)
    if method == "标准化":
        x = x.sub(x.mean(axis=1), axis=0).div(x.std(axis=1).replace(0, np.nan), axis=0)
    if method == "市值中性":
        size = np.log(
            fields["VAL.market_cap"].where((fields["VAL.market_cap"] > 0) & x.notna())
        )
        centered = size.sub(size.mean(axis=1), axis=0)
        values = x.where(size.notna())
        values = values.sub(values.mean(axis=1), axis=0)
        beta = (values * centered).sum(axis=1) / (centered**2).sum(axis=1).replace(
            0, np.nan
        )
        x = values - centered.mul(beta, axis=0)
    if method == "行业中性":
        for day, mapping in sectors.items():
            groups_day = [mapping.get(s[3:]) for s in x.columns]
            x.loc[day] -= x.loc[day].groupby(groups_day).transform("mean")
    return x


def factor_report(panel, key, req=None, db=None):
    """按日计算截面分层、相关性和覆盖率，至少 30 个有标签的共同样本。"""
    fields, _, eligible = panel
    groups = req.groups if req else 5
    observed, _ = target(fields, eligible, req.horizon if req else 5)
    x = compute(key, fields).where(eligible)
    if req:
        from .ranking import industries

        sectors = industries(db, x.index) if req.preprocess == "行业中性" else None
        x = transform(x, fields, req.preprocess, sectors)
    mask = x.notna() & observed.notna()
    good = mask.sum(axis=1) >= 30
    a, b = x.where(mask).loc[good], observed.where(mask).loc[good]
    if not len(a):
        raise Gap("有效因子样本不足，请扩展历史窗口或补齐字段")
    ranks = a.rank(axis=1, pct=True)
    ic = ranks.corrwith(b.rank(axis=1), axis=1)
    layers = [
        number(
            b.where((ranks > i / groups) & (ranks <= (i + 1) / groups))
            .mean(axis=1)
            .mean()
        )
        for i in range(groups)
    ]
    decay = {}
    for h in (1, 3, 5, 10, 20):
        future = target(fields, eligible, h)[0]
        common = x.notna() & future.notna()
        series = (
            x.where(common)
            .rank(axis=1)
            .corrwith(future.where(common).rank(axis=1), axis=1)
        )
        decay[str(h)] = number(series.where(common.sum(axis=1) >= 30).mean())
    return {
        "decay": decay,
        "peer": number(x.corrwith(compute(req.peer, fields), axis=1).mean())
        if req and req.peer
        else None,
        "spread": layers[-1] - layers[0]
        if None not in (layers[-1], layers[0])
        else None,
        "positive": number((ic.dropna() > 0).mean()),
        "factor": key,
        "days": int(ic.count()),
        "coverage": number(mask.sum().sum() / observed.count().sum()),
        "ic": number(a.corrwith(b, axis=1).mean()),
        "rank_ic": number(ic.mean()),
        "icir": number(ic.mean() / ic.std()) if ic.std() > 0 else None,
        "layers": layers,
        "periods": [
            number(part.mean())
            for part in np.array_split(ic.to_numpy(), 3)
            if len(part)
        ],
    }


def experiment(db, panel, rules, optimize, cost):
    """记录同一市场的重复研究次数，不影响独立组合计算。"""
    from ..backtesting.portfolio import evaluate

    report = evaluate(db, panel, rules, optimize, cost)
    usage = db.execute(
        """SELECT count(*) AS previous,
        coalesce(sum(jsonb_array_length(result->'trials')),0) AS trials
        FROM quant_experiment WHERE state='done' AND result ? 'trials'
        AND (request->'rules'->>'include_bj')::bool=%s
        AND result->>'test_start'<=%s AND result->>'end'>=%s""",
        (rules.include_bj, report["end"], report["test_start"]),
    ).fetchone()
    return dict(report, prior_trials=usage["trials"], prior_runs=usage["previous"])

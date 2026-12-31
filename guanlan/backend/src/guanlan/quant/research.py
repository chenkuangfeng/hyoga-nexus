"""用同一套当日规则做历史实验。各次实验锁定末段，不在末段搜索参数。"""

import numpy as np

from ..backtesting.data import target
from ..backtesting.portfolio import number
from ..selection.store import Gap
from .factors import compute


def factor_report(panel, key):
    """按日计算截面分层、相关性和覆盖率，至少 30 个有标签的共同样本。"""
    fields, _, eligible = panel
    observed, _ = target(fields, eligible)
    x = compute(key, fields).where(eligible)
    mask = x.notna() & observed.notna()
    good = mask.sum(axis=1) >= 30
    a, b = x.where(mask).loc[good], observed.where(mask).loc[good]
    if not len(a):
        raise Gap("有效因子样本不足，请扩展历史窗口或补齐字段")
    ranks = a.rank(axis=1, pct=True)
    ic = ranks.corrwith(b.rank(axis=1), axis=1)
    layers = [
        number(b.where((ranks > i / 5) & (ranks <= (i + 1) / 5)).mean(axis=1).mean())
        for i in range(5)
    ]
    return {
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

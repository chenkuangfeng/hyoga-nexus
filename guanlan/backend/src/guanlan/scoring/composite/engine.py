"""技术分独立保留，综合分只对可验证维度加权。"""

from collections import defaultdict
from math import isfinite
from statistics import fmean

WEIGHTS = {"技术": 20, "基本面": 20, "估值": 15, "资金": 15, "风险": 10, "量化": 20}
FIELDS = {
    "基本面": ("roe", "growth"),
    "估值": ("pe", "pb"),
    "资金": ("flow",),
    "风险": ("volatility", "drawdown"),
}


def percentiles(rows):
    """同市场的固定截面按平均秩处理并列值，不足三十只的分项保持缺失。"""
    grouped = defaultdict(list)
    out = defaultdict(dict)
    for symbol, values in rows.items():
        for key, v in values.items():
            if v is not None and isfinite(v):
                grouped[symbol[:2], key].append((v, symbol))
    for (_, key), items in grouped.items():
        if len(items) < 30:
            continue
        items.sort()
        i = 0
        while i < len(items):
            j = i + 1
            while j < len(items) and items[j][0] == items[i][0]:
                j += 1
            rank = (i + j - 1) * 50 / (len(items) - 1)
            for _, s in items[i:j]:
                out[s][key] = (
                    100 - rank
                    if key in ("pe", "pb", "volatility", "drawdown")
                    else rank
                )
            i = j
    return out


def combine(raw, ranks, technical, quant):
    """缺技术分或覆盖不足时不产生总分。AI 不属于权重体系。"""
    scores = {"技术": technical, "量化": quant.get("score")}
    for name, keys in FIELDS.items():
        scores[name] = (
            round(fmean(ranks[k] for k in keys), 2)
            if all(k in ranks for k in keys)
            else None
        )
    coverage = sum(WEIGHTS[k] for k, v in scores.items() if v is not None)
    contributions = {
        k: round(v * WEIGHTS[k] / coverage, 3)
        for k, v in scores.items()
        if v is not None
    }
    return {
        "scores": scores,
        "coverage": coverage,
        "raw": raw,
        "parts": quant.get("parts", {}),
        "contributions": contributions,
        "total": round(sum(contributions.values()), 2)
        if technical is not None and coverage >= 70
        else None,
    }

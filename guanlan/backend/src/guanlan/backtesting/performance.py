"""按交易日收盘净值复利汇总，基于 252 个交易日和零无风险利率。"""

from math import sqrt
from statistics import fmean, stdev


def summarize(curve):
    """保留月度复利和按峰值计算的回撤区间，未恢复的末段单独标记。"""
    last = peak = 1
    returns = []
    months = {}
    periods = []
    current = None
    for row in curve:
        day, nav = row["day"], row["nav"]
        change = nav / last - 1
        last = nav
        returns.append(change)
        month = day[:7]
        months[month] = (1 + months.get(month, 0)) * (1 + change) - 1
        peak = max(peak, nav)
        drawdown = nav / peak - 1
        row.update(change=change, drawdown=drawdown)
        if drawdown < 0:
            if current is None:
                current = {"start": day, "end": None, "depth": drawdown, "days": 0}
                periods.append(current)
            current["depth"] = min(current["depth"], drawdown)
            current["days"] += 1
        elif current:
            current["end"] = day
            current = None
    std = stdev(returns) if len(returns) > 1 else 0
    return {
        "monthly": months,
        "periods": sorted(periods, key=lambda p: p["depth"])[:10],
        "sharpe": fmean(returns) / std * sqrt(252) if std else None,
        "volatility": std * sqrt(252) if len(returns) > 1 else None,
    }

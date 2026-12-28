"""按价格网格估算成交成本。日线均为原币、不复权，换手率使用小数。"""

from collections import defaultdict
from datetime import date
from math import isfinite

import numpy as np

VERSION = "cyq150-v1"
WINDOW = 120


def distribution(bars: list[dict], *, grid: bool = False) -> dict:
    """仅使用最近连续有效换手窗口。三角密度按日归一后叠加，窄幅和一字板落到最近价档。"""
    recent = []
    for bar in reversed(bars[-WINDOW:]):
        rate = bar.get("turnover")
        if rate is None or not isfinite(rate) or rate < 0:
            break
        recent.append(bar)
    if not recent:
        return {}
    # 从新到旧，某日留下的筹码只受它之后的换手影响。
    rates = np.minimum([r["turnover"] for r in recent], 1.0)
    retained = rates * np.cumprod(np.r_[1.0, 1.0 - rates[:-1]])
    if retained.sum() <= 0:
        return {}
    o, h, l, c = np.array(
        [[r[k] for k in ("opening", "high", "low", "closing")] for r in recent],
        dtype=float,
    ).T
    peak = (o + h + l + c) / 4
    prices = (
        np.linspace(l.min(), h.max(), 150) if h.max() > l.min() else np.array([l.min()])
    )
    # 通过分布函数在档位中点处积分，窄幅交易不会因网格没有落在区间内而丢失。
    edges = (prices[1:] + prices[:-1]) / 2
    width = h - l
    regular = width > 0
    weights = np.zeros(len(prices))
    if regular.any():
        low, high, mode, span = (a[regular, None] for a in (l, h, peak, width))
        x = np.clip(edges, low, high)
        cdf = np.where(
            x <= mode,
            (x - low) ** 2 / (span * (mode - low)),
            1 - (high - x) ** 2 / (span * (high - mode)),
        )
        mass = np.diff(cdf, axis=1, prepend=0.0, append=1.0)
        weights = (mass * retained[regular, None]).sum(axis=0)
    np.add.at(weights, np.searchsorted(edges, peak[~regular]), retained[~regular])
    weights = np.maximum(weights, 0)
    weights /= weights.sum()
    lo, lo70, hi70, hi = prices[
        np.searchsorted(weights.cumsum(), [0.05, 0.15, 0.85, 0.95])
    ].tolist()
    result = {
        "algorithm": VERSION,
        "sample_days": len(recent),
        "average_cost": float(weights @ prices),
        "profit_ratio": min(1.0, float(weights[prices < c[0]].sum())),
        "cost_low": lo,
        "cost_high": hi,
        "concentration": (hi - lo) / (hi + lo),
        "cost_low70": lo70,
        "cost_high70": hi70,
        "concentration70": (hi70 - lo70) / (hi70 + lo70),
    }
    if grid:
        result.update(prices=prices.tolist(), weights=weights.tolist())
    return result


def aligned(
    db, symbols: list[str], end: date, limit: int | None = None
) -> dict[str, list[dict]]:
    """合并本地行情、开市日和停牌状态。缺日历时不推测休市，缺成交量仍可使用价格。"""
    bars = defaultdict(dict)
    for row in db.facts(
        "daily_bar",
        """SELECT symbol,day,opening::DOUBLE AS opening,high::DOUBLE AS high,
        low::DOUBLE AS low,closing::DOUBLE AS closing,volume::DOUBLE AS volume,
        turnover::DOUBLE AS turnover,provider,fetched_at FROM daily_bar
        WHERE symbol=ANY(?) AND day<=? AND adjust='none'
        QUALIFY row_number() OVER(PARTITION BY symbol ORDER BY day DESC)<=?""",
        (symbols, end, limit or 2147483647),
        symbols=symbols,
        hi=end,
    ):
        bars[row["symbol"]][row["day"]] = row
    if not bars:
        return {}
    start = min(min(rows) for rows in bars.values())
    calendars = defaultdict(set)
    for r in db.execute(
        """SELECT market,business_date FROM trade_calendar
        WHERE market=ANY(%s) AND is_open AND business_date BETWEEN %s AND %s""",
        (sorted({s[:2] for s in symbols}), start, end),
    ):
        calendars[r["market"]].add(r["business_date"])
    suspended = defaultdict(set)
    for r in db.facts(
        "security_status",
        """SELECT symbol,business_date FROM security_status
        WHERE symbol=ANY(?) AND suspended AND business_date BETWEEN ? AND ?""",
        (symbols, start, end),
        symbols=symbols,
        lo=start,
        hi=end,
    ):
        suspended[r["symbol"]].add(r["business_date"])
    result = {}
    for symbol, history in bars.items():
        first = min(history)
        days = set(history) | calendars[symbol[:2]] | suspended[symbol]
        timeline = []
        for day in sorted(d for d in days if d >= first):
            row = history.get(day, {"day": day})
            if day in suspended[symbol] or row.get("volume") == 0:
                row["status"] = "suspended"
            elif any(
                row.get(k) is None or not isfinite(row[k]) or row[k] <= 0
                for k in ("opening", "high", "low", "closing")
            ):
                row["status"] = "gap"
            else:
                row["status"] = "ok"
            row["calendar_open"] = day in calendars[symbol[:2]]
            timeline.append(row)
        result[symbol] = timeline
    return result


def chips(bars: list[dict], *, output_from=None):
    """与输入等长。停牌跳过，未知断档重置；预热日不计算整张网格。"""
    window = []
    for bar in bars:
        if bar.get("status") == "gap":
            window.clear()
        if bar.get("status", "ok") != "ok":
            yield {}
            continue
        window.append(bar)
        window = window[-WINDOW:]
        yield {} if output_from and bar["day"] < output_from else distribution(window)

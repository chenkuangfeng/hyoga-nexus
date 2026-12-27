"""只用本地不复权日线推导指标，按交易日正序计算，禁止未来数据进入历史输出。"""

from math import sqrt
from statistics import fmean

from psycopg import Connection

from .tet import Window


def technical(bars: list[dict]):
    """按可用样本输出 MA、MACD、KDJ、Wilder RSI 和总体标准差布林带。"""
    closes = []
    k = d = 50.0
    gain = loss = dea = 0.0
    for i, bar in enumerate(bars):
        c = bar["closing"]
        closes.append(c)
        row = {}
        for period in (5, 10, 20):
            if len(closes) >= period:
                row[f"ma{period}"] = fmean(closes[-period:])
        if i >= 19:
            mid = row["ma20"]
            width = 2 * sqrt(fmean((x - mid) ** 2 for x in closes[-20:]))
            row.update(boll_upper=mid + width, boll_mid=mid, boll_lower=mid - width)
        if not i:
            fast = slow = c
        fast += (c - fast) * 2 / 13
        slow += (c - slow) * 2 / 27
        dif = fast - slow
        dea += (dif - dea) * 2 / 10
        if i >= 33:
            row.update(dif=dif, dea=dea, macd=2 * (dif - dea))
        if i >= 8:
            recent = bars[i - 8 : i + 1]
            low = min(b["low"] for b in recent)
            high = max(b["high"] for b in recent)
            rsv = 100 * (c - low) / (high - low) if high > low else 50.0
            k = (2 * k + rsv) / 3
            d = (2 * d + k) / 3
            row.update(k=k, d=d, j=3 * k - 2 * d)
        if i:
            delta = c - closes[-2]
            gain += (max(delta, 0) - gain) / min(i, 14)
            loss += (max(-delta, 0) - loss) / min(i, 14)
            if i >= 14 and gain + loss:
                row["rsi14"] = 100 * gain / (gain + loss)
        yield row


def chips(bars: list[dict]):
    """以每日四价均值近似成交成本，按换手率衰减。缺失换手时重新积累样本。"""
    costs = []
    for bar in bars:
        rate = bar["turnover"]
        if rate is None or rate < 0:
            costs.clear()
            yield {}
            continue
        price = fmean(bar[key] for key in ("opening", "high", "low", "closing"))
        costs.append((price, min(rate, 1.0)))
        costs = costs[-120:]
        remaining = 1.0
        weights = []
        for price, rate in reversed(costs):
            weights.append((price, remaining * rate))
            remaining *= 1 - rate
        total = sum(w for _, w in weights)
        if total <= 0:
            yield {}
            continue
        weights.sort()

        def quantile(q, weights=weights, total=total):
            accum = 0.0
            for price, weight in weights:
                accum += weight
                if accum >= total * q:
                    return price
            return weights[-1][0]

        lo, hi = quantile(0.05), quantile(0.95)
        yield {
            "sample_days": len(costs),
            "cost_low": lo,
            "cost_high": hi,
            "average_cost": sum(p * w for p, w in weights) / total,
            "concentration": (hi - lo) / (hi + lo),
            "profit_ratio": sum(w for p, w in weights if p < bar["closing"]) / total,
        }


def derive(db: Connection, window: Window):
    """取单个自选股截至窗口末日的日线预热，返回窗口内有有效指标的行。"""
    (symbol,) = window.symbols
    bars = db.execute(
        """SELECT day, opening::float8, high::float8, low::float8,
        closing::float8, turnover::float8 FROM daily_bar
        WHERE symbol=%s AND day<=%s AND adjust='none' ORDER BY day""",
        (symbol, window.end),
    ).fetchall()
    compute = technical if window.dataset == "技术指标" else chips
    return (
        dict(security_id=symbol, trade_date=str(bar["day"]), **values)
        for bar, values in zip(bars, compute(bars))
        if values and bar["day"] >= window.start
    )

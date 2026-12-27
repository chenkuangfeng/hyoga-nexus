"""只用本地不复权日线推导指标，按交易日正序计算，禁止未来数据进入历史输出。"""

from math import sqrt
from statistics import fmean

from psycopg import Connection

from ..scoring.config import Params
from .tet import Window


def advance(state: dict, bars: list[dict], params: Params) -> dict:
    """对最后一条有效日线递推一次。调用方保留足够的滚动窗口和独立股票状态。"""
    n = state["count"] = state.get("count", 0) + 1
    close = bars[-1]["closing"]
    row = {}
    for period in params.ma:
        if n >= period:
            row[f"ma{period}"] = fmean(b["closing"] for b in bars[-period:])
    period, multiple = params.boll
    if n >= period:
        values = [b["closing"] for b in bars[-period:]]
        mid = fmean(values)
        width = multiple * sqrt(fmean((x - mid) ** 2 for x in values))
        row.update(boll_upper=mid + width, boll_mid=mid, boll_lower=mid - width)
    fast, slow, signal = params.macd
    for key, span in (("fast", fast), ("slow", slow)):
        old = state.get(key, close)
        state[key] = old + (close - old) * 2 / (span + 1)
    dif = state["fast"] - state["slow"]
    dea = state.get("dea", 0)
    state["dea"] = dea = dea + (dif - dea) * 2 / (signal + 1)
    if n >= slow + signal - 1:
        row.update(dif=dif, dea=dea, macd=params.macd_multiplier * (dif - dea))
    period, ks, ds = params.kdj
    if n >= period:
        recent = bars[-period:]
        low = min(b["low"] for b in recent)
        high = max(b["high"] for b in recent)
        rsv = 100 * (close - low) / (high - low) if high > low else params.kdj_flat
        state["k"] = k = ((ks - 1) * state.get("k", params.kdj_initial) + rsv) / ks
        state["d"] = d = ((ds - 1) * state.get("d", params.kdj_initial) + k) / ds
        row.update(k=k, d=d, j=3 * k - 2 * d)
    if n > 1:
        delta = close - bars[-2]["closing"]
        for key, value in (("gain", max(delta, 0)), ("loss", max(-delta, 0))):
            old = state.get(key, 0)
            state[key] = old + (value - old) / min(n - 1, params.rsi)
        if n > params.rsi:
            total = state["gain"] + state["loss"]
            row["rsi"] = 100 * state["gain"] / total if total else params.rsi_flat
    return row


def technical(bars: list[dict]):
    """保留采集表原有输出契约，包括全平时不写入 RSI。"""
    state = {}
    params = Params()
    for i in range(len(bars)):
        row = advance(state, bars[max(0, i - 59) : i + 1], params)
        row.pop("ma60", None)
        rsi = row.pop("rsi", None)
        if rsi is not None and state["gain"] + state["loss"]:
            row["rsi14"] = rsi
        yield row


def chips(bars: list[dict], *, output_from=None):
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
        # 预热期仅累积成本，避免全市场单日筛选反复计算历史分位。
        if output_from and bar["day"] < output_from:
            yield {}
            continue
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
        (symbol, window.end), symbols={symbol},
    ).fetchall()
    compute = technical if window.dataset == "技术指标" else chips
    return (
        dict(security_id=symbol, trade_date=str(bar["day"]), **values)
        for bar, values in zip(bars, compute(bars))
        if values and bar["day"] >= window.start
    )

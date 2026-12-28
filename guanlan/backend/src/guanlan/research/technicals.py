"""单股不复权日 K 截面。全部运算只以请求日及之前的本地记录为输入。"""

from datetime import date

import numpy as np
import talib
from talib import abstract

from ..collection.chips import aligned, distribution
from .strokes import analyze_strokes

STANDARD = {
    "SMA": 20,
    "EMA": 20,
    "MACD": None,
    "RSI": 14,
    "BBANDS": 20,
    "ATR": 14,
    "ADX": 14,
    "OBV": None,
    "MFI": 14,
    "KAMA": 30,
    "SAR": None,
}
# 固定标识对应中文名，避免随第三方返回顺序改变对应关系。
NAMES = {
    "2CROWS": "两只乌鸦",
    "3BLACKCROWS": "三只乌鸦",
    "3INSIDE": "三内部涨跌",
    "3LINESTRIKE": "三线打击",
    "3OUTSIDE": "三外部涨跌",
    "3STARSINSOUTH": "南方三星",
    "3WHITESOLDIERS": "红三兵",
    "ABANDONEDBABY": "弃婴",
    "ADVANCEBLOCK": "大敌当前",
    "BELTHOLD": "捉腰带线",
    "BREAKAWAY": "脱离",
    "CLOSINGMARUBOZU": "收盘光头光脚",
    "CONCEALBABYSWALL": "藏婴吞没",
    "COUNTERATTACK": "反击线",
    "DARKCLOUDCOVER": "乌云盖顶",
    "DOJI": "十字星",
    "DOJISTAR": "十字星线",
    "DRAGONFLYDOJI": "蜻蜓十字",
    "ENGULFING": "吞没",
    "EVENINGDOJISTAR": "黄昏十字星",
    "EVENINGSTAR": "黄昏星",
    "GAPSIDESIDEWHITE": "跳空并列阳线",
    "GRAVESTONEDOJI": "墓碑十字",
    "HAMMER": "锤头线",
    "HANGINGMAN": "上吊线",
    "HARAMI": "孕线",
    "HARAMICROSS": "十字孕线",
    "HIGHWAVE": "高浪线",
    "HIKKAKE": "陷阱",
    "HIKKAKEMOD": "修正陷阱",
    "HOMINGPIGEON": "家鸽",
    "IDENTICAL3CROWS": "三只相同乌鸦",
    "INNECK": "颈内线",
    "INVERTEDHAMMER": "倒锤头",
    "KICKING": "反冲",
    "KICKINGBYLENGTH": "长线反冲",
    "LADDERBOTTOM": "梯底",
    "LONGLEGGEDDOJI": "长脚十字",
    "LONGLINE": "长线",
    "MARUBOZU": "光头光脚",
    "MATCHINGLOW": "相同低价",
    "MATHOLD": "铺垫",
    "MORNINGDOJISTAR": "早晨十字星",
    "MORNINGSTAR": "早晨之星",
    "ONNECK": "颈上线",
    "PIERCING": "刺透",
    "RICKSHAWMAN": "黄包车夫",
    "RISEFALL3METHODS": "升降三法",
    "SEPARATINGLINES": "分离线",
    "SHOOTINGSTAR": "射击之星",
    "SHORTLINE": "短线",
    "SPINNINGTOP": "纺锤线",
    "STALLEDPATTERN": "停顿",
    "STICKSANDWICH": "条形三明治",
    "TAKURI": "探水竿",
    "TASUKIGAP": "跳空并列",
    "THRUSTING": "插入线",
    "TRISTAR": "三星",
    "UNIQUE3RIVER": "奇特三河底",
    "UPSIDEGAP2CROWS": "向上跳空两只乌鸦",
    "XSIDEGAP3METHODS": "跳空三法",
}
# 明确知道方向和跨度的形态才核验趋势。十字星等中性图形无论原始符号均不推断方向。
REVERSALS = {
    1: {"HAMMER", "HANGINGMAN", "INVERTEDHAMMER", "SHOOTINGSTAR"},
    2: {
        "ENGULFING",
        "HARAMI",
        "HARAMICROSS",
        "PIERCING",
        "DARKCLOUDCOVER",
        "COUNTERATTACK",
        "HOMINGPIGEON",
        "MATCHINGLOW",
    },
    3: {
        "MORNINGSTAR",
        "MORNINGDOJISTAR",
        "EVENINGSTAR",
        "EVENINGDOJISTAR",
        "3BLACKCROWS",
        "3WHITESOLDIERS",
        "3INSIDE",
        "3OUTSIDE",
        "ABANDONEDBABY",
    },
}


def cn_sma(
    values: np.ndarray, n: int, m: int = 1, initial: float | None = None
) -> np.ndarray:
    """国内 SMA 递推，默认首个观测作初值，K/D 显式指定 50。"""
    if not 1 <= m <= n:
        raise ValueError("invalid_sma")
    result = np.empty(len(values))
    state = initial
    for i, x in enumerate(values):
        state = x if state is None else (m * x + (n - m) * state) / n
        result[i] = state
    return result


def domestic(data: dict) -> dict:
    """国内 RSI、乖离率和 KDJ。无振幅时 RSV 与无涨跌时 RSI 均为 50。"""
    close = data["close"]
    delta = np.diff(close)
    out = {}
    for n in (6, 12, 24):
        out[f"bias{n}"] = (
            float(100 * (close[-1] / close[-n:].mean() - 1))
            if len(close) >= n
            else None
        )
        rsi = None
        if len(delta) >= n:
            gain = cn_sma(np.maximum(delta, 0), n)[-1]
            change = cn_sma(np.abs(delta), n)[-1]
            rsi = float(100 * gain / change) if change else 50.0
        out[f"rsi{n}"] = rsi
    if len(close) >= 9:
        low = talib.MIN(data["low"], 9)[8:]
        high = talib.MAX(data["high"], 9)[8:]
        rsv = np.divide(
            100 * (close[8:] - low),
            high - low,
            out=np.full_like(low, 50.0),
            where=high > low,
        )
        k = cn_sma(rsv, 3, initial=50.0)
        d = cn_sma(k, 3, initial=50.0)
        out.update(k=float(k[-1]), d=float(d[-1]), j=float(3 * k[-1] - 2 * d[-1]))
    else:
        out.update(k=None, d=None, j=None)
    return out


def standard(data: dict) -> dict:
    """按实际参数取 lookback，不修改 TA-Lib 全局设置。成交量缺失只重置量价指标。"""
    result = {}
    for name, period in STANDARD.items():
        fn = abstract.Function(name)
        if period:
            fn.set_parameters({"timeperiod": period})
        inputs = data
        if name in ("OBV", "MFI"):
            missing = np.flatnonzero(~np.isfinite(data["volume"]))
            if missing.size:
                inputs = {k: v[missing[-1] + 1 :] for k, v in data.items()}
        n = len(inputs["close"])
        buffer = (
            (period or 0)
            if "Function has an unstable period" in (fn.info["function_flags"] or [])
            else 0
        )
        required = fn.lookback + 1 + buffer
        values = {}
        if n >= required:
            raw = fn(inputs)
            for key, array in zip(
                fn.output_names, raw if isinstance(raw, list) else [raw], strict=True
            ):
                if np.isfinite(array[-1]):
                    values[key] = float(array[-1])
        result[name] = {
            "period": period,
            "samples": n,
            "required": required,
            "buffer": buffer,
            "values": values,
        }
    return result


def structures(data: dict) -> list[dict]:
    """仅当最后一根首次收盘越过既有颈线或收缩区上沿时记录结构突破。"""
    c, h, l = (data[k] for k in ("close", "high", "low"))
    v = data.get("volume")
    found = []
    if len(c) >= 21 and c[-1] > max(h[-21:-1]):
        found.append(
            {"name": "20 日新高突破", "code": "BREAK20", "level": float(max(h[-21:-1]))}
        )
    if len(c) >= 31 and v is not None:
        highs = h[-31:-1].reshape(3, 10).max(axis=1)
        lows = l[-31:-1].reshape(3, 10).min(axis=1)
        ranges = highs / lows - 1
        volumes = v[-31:-1].reshape(3, 10).mean(axis=1)
        if (
            ranges[0] > ranges[1] > ranges[2]
            and lows[0] < lows[1] < lows[2]
            and volumes[0] > volumes[1] > volumes[2]
            and v[-1] > volumes[2]
            and c[-1] > highs.max()
        ):
            found.append(
                {"name": "波动收缩放量突破", "code": "VCP", "level": float(highs.max())}
            )
    # 两侧各两根确认局部低点；确认日前已越过颈线的历史结构不可重复触发。
    troughs = [
        i
        for i in range(max(2, len(c) - 60), len(c) - 3)
        if l[i] < min(l[i - 2 : i]) and l[i] <= min(l[i + 1 : i + 3])
    ]
    if len(troughs) >= 2:
        a, b = troughs[-2:]
        neck = max(h[a + 1 : b])
        if (
            b - a >= 5
            and abs(l[b] / l[a] - 1) <= 0.03
            and neck >= 1.05 * max(l[a], l[b])
            and max(c[b:-1]) <= neck < c[-1]
        ):
            found.append(
                {"name": "双底颈线突破", "code": "DOUBLE_BOTTOM", "level": float(neck)}
            )
    return found


def patterns(data: dict, days: list) -> list[dict]:
    """最近 20 根有效日 K 初筛及确认。趋势窗口严格截止于组合起点之前。"""
    close = data["close"]
    found = []
    for code in talib.get_function_groups()["Pattern Recognition"]:
        tag = code[3:]
        fn = abstract.Function(code)
        if len(days) <= fn.lookback:
            continue
        signals = fn(data)
        width = next((w for w, names in REVERSALS.items() if tag in names), None)
        for i in np.flatnonzero(signals[-20:]) + max(0, len(days) - 20):
            trend = None
            confirmed = False
            if width and i >= width + 5:
                trend = float(close[i - width] / close[i - width - 5] - 1)
                confirmed = abs(trend) >= 0.02 and trend * signals[i] < 0
            found.append(
                {
                    "day": days[i],
                    "code": code,
                    "name": NAMES[tag],
                    "english": fn.info["display_name"],
                    "signal": int(signals[i]),
                    "trend": trend,
                    "confirmed": bool(confirmed),
                }
            )
    for i in range(max(0, len(days) - 20), len(days)):
        for event in structures({k: values[: i + 1] for k, values in data.items()}):
            found.append({**event, "day": days[i], "confirmed": True})
    return sorted(found, key=lambda r: (r["day"], r["confirmed"]), reverse=True)


def analyze(timeline: list[dict]) -> dict:
    """返回截止日最后一个状态及连续交易段计算值；停牌和断档日不冒用上一交易日数值。"""
    rows = []
    last_gap = None
    for bar in timeline:
        if bar["status"] == "gap":
            last_gap = bar["day"]
            rows.clear()
        elif bar["status"] == "ok":
            rows.append(bar)
    result = {
        "status": timeline[-1]["status"] if timeline else "missing",
        "last_gap": last_gap,
        "day": timeline[-1]["day"] if timeline else None,
        "samples": len(rows),
        "calendar_missing": sum(not b["calendar_open"] for b in rows),
        "library": talib.__version__,
        "pattern_count": len(NAMES),
    }
    if result["status"] != "ok":
        return result
    data = {
        key: np.array([r[field] for r in rows], dtype=float)
        for key, field in (
            ("open", "opening"),
            ("high", "high"),
            ("low", "low"),
            ("close", "closing"),
            ("volume", "volume"),
        )
    }
    return {
        **result,
        "close": float(data["close"][-1]),
        "providers": sorted({r["provider"] for r in rows}),
        "periods": periods(rows) if isinstance(rows[-1]["day"], date) else [],
        "standard": standard(data),
        "domestic": domestic(data),
        "patterns": patterns(data, [r["day"] for r in rows]),
        "chips": distribution(rows, grid=True) or None,
    }


def snapshot(db, symbol: str, as_of: date) -> dict:
    """按交易日期裁剪当前库，不重建已覆盖的行情修订。"""
    return {
        "symbol": symbol,
        "as_of": as_of,
        **analyze(aligned(db, [symbol], as_of).get(symbol, [])),
    }


def divergence(close: np.ndarray, days: list) -> list[dict]:
    """仅报告本期刚确认的收盘价与 RSI14 背离，最多向前寻找 60 期。"""
    if len(close) < 20:
        return []
    rsi = talib.RSI(close, timeperiod=14)
    b = len(close) - 3
    for sign, label in ((1, "顶"), (-1, "底")):
        x = sign * close

        def pivot(i, x=x):
            return x[i] > max(x[i - 2 : i]) and x[i] > max(x[i + 1 : i + 3])

        if not pivot(b):
            continue
        a = next((i for i in range(b - 1, max(13, b - 61), -1) if pivot(i)), None)
        if a is not None and x[b] > x[a] and sign * (rsi[b] - rsi[a]) < 0:
            return [
                {
                    "name": f"RSI14 {label}背离",
                    "first": days[a],
                    "second": days[b],
                    "prices": [float(close[a]), float(close[b])],
                    "rsi": [float(rsi[a]), float(rsi[b])],
                }
            ]
    return []


def periods(rows: list[dict]) -> list[dict]:
    """连续有效日 K 转为已确认周月 K。首组可能截断，尾组尚无后续交易证据。"""
    from itertools import groupby

    result = []
    for label, key in (
        ("日", None),
        ("周", lambda r: r["day"].isocalendar()[:2]),
        ("月", lambda r: (r["day"].year, r["day"].month)),
    ):
        bars = rows
        confirmed = rows[-1]["day"]
        if key:
            groups = [list(g) for _, g in groupby(rows, key)]
            confirmed = groups[-1][0]["day"]
            bars = [
                {
                    "day": g[-1]["day"],
                    "confirmed": groups[i+1][0]["day"],
                    "opening": g[0]["opening"],
                    "closing": g[-1]["closing"],
                    "high": max(r["high"] for r in g),
                    "low": min(r["low"] for r in g),
                    "volume": sum(r["volume"] for r in g)
                    if all(r["volume"] is not None for r in g)
                    else None,
                }
                for i, g in enumerate(groups[1:-1], 1)
            ]
        if not bars:
            result.append({"period": label, "samples": 0, "signals": []})
            continue
        days = [r["day"] for r in bars]
        series = {
            k: np.array([r[field] for r in bars], dtype=float)
            for k, field in (
                ("close", "closing"),
                ("high", "high"),
                ("low", "low"),
                ("volume", "volume"),
            )
        }
        signals = structures(series)
        for signal in signals:
            signal["name"] = signal["name"].replace("20 日", f"20 {label}")
        result.append(
            {
                "period": label,
                "samples": len(bars),
                "confirmed": confirmed,
                **{
                    k: bars[-1][k]
                    for k in ("day", "opening", "high", "low", "closing", "volume")
                },
                "strokes": analyze_strokes(bars),
                "signals": signals + divergence(series["close"], days),
            }
        )
    return result

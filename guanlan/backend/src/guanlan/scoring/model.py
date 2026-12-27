"""纯技术评分。输入为按时间升序的已预热窗口；不读数据库或系统时间。"""

import itertools
from bisect import bisect_right
from decimal import Decimal
from math import fsum
from statistics import fmean

from .config import Rules


def rule(condition, values, hit, maximum, earned=None):
    """保留每个判断的原始输入。分档规则只记录被选中的唯一档位。"""
    return {
        "condition": condition,
        "values": values,
        "matched": bool(hit),
        "rawMax": maximum,
        "rawScore": (maximum if earned is None else earned) if hit else 0,
    }


def band(name, value, bounds, points, maximum=None):
    """升序左闭右开区间。"""
    i = bisect_right(bounds, value)
    test = (
        (f"{bounds[i - 1]} ≤ " if i else "")
        + name
        + (f" < {bounds[i]}" if i < len(bounds) else "")
    )
    return rule(
        test,
        {name: value},
        True,
        maximum if maximum is not None else max(points),
        points[i],
    )


def gt(left, a, right, b, points):
    return rule(f"{left} > {right}", {left: a, right: b}, a > b, points)


def cross(rows, left, right, days, points):
    """今日仍为多头且含今日在内最近 days 期存在从不高于到高于的穿越。"""
    recent = rows[-days - 1 :]
    offsets = [
        i - days
        for i in range(1, days + 1)
        if recent[i - 1][left] <= recent[i - 1][right]
        and recent[i][left] > recent[i][right]
    ]
    last = recent[-1]
    return rule(
        f"近{days}期金叉且 {left} > {right}",
        {
            left: last[left],
            right: last[right],
            "金叉距今期数": -offsets[-1] if offsets else None,
        },
        offsets and last[left] > last[right],
        points,
    )


def ma(rows, r):
    """相邻均线排列及斜率。"""
    keys = ["closing", *(f"ma{p}" for p in r.ma)]
    last = rows[-1]
    items = [
        gt(a, last[a], b, last[b], p) for a, b, p in zip(keys, keys[1:], r.ma_points)
    ]
    for key, lag, p in zip((keys[1], keys[3], keys[4]), r.ma_lags, r.ma_points[4:]):
        items.append(gt(key, last[key], f"{lag}期前{key}", rows[-1 - lag][key], p))
    return items


def macd(rows, r):
    """柱值保留正负号。"""
    a, b = rows[-1], rows[-2]
    p = r.macd_points
    return [
        gt("DIF", a["dif"], "零轴", r.macd_zero, p[0]),
        gt("DEA", a["dea"], "零轴", r.macd_zero, p[1]),
        gt("DIF", a["dif"], "DEA", a["dea"], p[2]),
        gt("DIF", a["dif"], "昨日DIF", b["dif"], p[3]),
        gt("柱值", a["macd"], "昨日柱值", b["macd"], p[4]),
        cross(rows, "dif", "dea", r.cross_days, p[5]),
    ]


def vol(rows, r):
    """相对量的基准不含当日，均量趋势及上涨量占比含当日。"""
    a = rows[-1]
    v = a["V"]
    cap = max(*r.up_points, *r.down_points, r.flat_points)
    if a["closing"] > rows[-2]["closing"]:
        item = band("上涨 V", v, r.up_bounds, r.up_points, cap)
    elif a["closing"] < rows[-2]["closing"]:
        item = band("下跌 V", v, r.down_bounds, r.down_points, cap)
    else:
        item = rule("平盘", {"V": v}, True, cap, r.flat_points)
    item["values"].update({"收盘": a["closing"], "昨收": rows[-2]["closing"]})
    averages = {p: fmean(b["volume"] for b in rows[-p:]) for p in r.volume_ma}
    items = [item] + [
        gt(f"VOL{x}", averages[x], f"VOL{y}", averages[y], p)
        for x, y, p in zip(r.volume_ma, r.volume_ma[1:], r.volume_points)
    ]
    recent = rows[-r.share_days - 1 :]
    total = fsum(b["volume"] for b in recent[1:])
    up = fsum(
        b["volume"]
        for prev, b in itertools.pairwise(recent)
        if b["closing"] > prev["closing"]
    )
    items.append(band("R", up / total, r.share_bounds, r.share_points))
    return items


def rsi(rows, r):
    """Wilder RSI 分档。"""
    return [band("RSI", rows[-1]["rsi"], r.rsi_bounds, r.rsi_points)]


def kdj(rows, r):
    """K、D、J 与短期交叉。"""
    a, b = rows[-1], rows[-2]
    p = r.kdj_points
    lo, hi = r.k_bounds
    return [
        gt("K", a["k"], "D", a["d"], p[0]),
        gt("K", a["k"], "昨日K", b["k"], p[1]),
        gt("J", a["j"], "昨日J", b["j"], p[2]),
        rule(f"{lo} ≤ K ≤ {hi}", {"K": a["k"]}, lo <= a["k"] <= hi, p[3]),
        cross(rows, "k", "d", r.cross_days, p[4]),
    ]


def boll(rows, r):
    """上轨及超上轨第一档的上端点均归入左侧区间。"""
    a = rows[-1]
    low, high = a["boll_lower"], a["boll_upper"]
    values = {"下轨": low, "上轨": high, "中轨": a["boll_mid"], "收盘": a["closing"]}
    cap = max(r.boll_flat, *r.boll_points)
    if high == low:
        return [rule("上下轨相等", values, True, cap, r.boll_flat)]
    pos = (a["closing"] - low) / (high - low)
    values["P"] = pos
    bounds = (*r.boll_bounds[:4], r.boll_upper, r.boll_bounds[-1])
    i = sum(pos >= limit if j < 4 else pos > limit for j, limit in enumerate(bounds))
    conditions = [
        f"P < {bounds[0]}",
        *[f"{l} ≤ P < {h}" for l, h in itertools.pairwise(bounds[:4])],
        f"{bounds[3]} ≤ P ≤ {bounds[4]}",
        f"{bounds[4]} < P ≤ {bounds[5]}",
        f"P > {bounds[5]}",
    ]
    return [rule(conditions[i], values, True, cap, r.boll_points[i])]


MODULES = {"ma": ma, "macd": macd, "vol": vol, "rsi": rsi, "kdj": kdj, "boll": boll}


def risks(rows, r):
    """按规则顺序分配实际扣分，保留被互斥或封顶抵消的触发原因。"""
    a = rows[-1]
    c = a["closing"]
    prev = rows[-2]["closing"]

    # 使用价格的十进制表示求比例，避免 10.80 对 10.00 被二进制减法误判为超过 8%。
    def delta(value, reference):
        return Decimal(str(value)) - Decimal(str(reference))

    change = float(delta(c, prev) / Decimal(str(prev)))
    ref = rows[-1 - r.surge_days]["closing"]
    surge = float(delta(c, ref) / Decimal(str(ref)))
    span = delta(a["high"], a["low"])
    amplitude = float(span / Decimal(str(prev)))
    upper = float(delta(a["high"], max(c, a["opening"])) / span) if span else 0
    peak = max(
        reversed(rows[-r.divergence_days - 1 : -1]), key=lambda row: row["closing"]
    )
    v = a["V"]
    checks = []
    for period, limit in zip((r.ma[0], r.ma[2]), r.bias):
        avg = a[f"ma{period}"]
        bias = float(delta(c, avg) / Decimal(str(avg)))
        checks.append((f"MA{period}乖离 > {limit:g}", {"乖离": bias}, bias > limit))
    lo, hi = r.stall_range
    checks.extend(
        [
            (f"{r.surge_days}期涨幅 > {r.surge:g}", {"涨幅": surge}, surge > r.surge),
            (
                f"放量滞涨 V ≥ {r.stall_volume:g} 且 {lo:g} ≤ 涨幅 ≤ {hi:g}",
                {"V": v, "涨幅": change},
                v >= r.stall_volume and lo <= change <= hi,
            ),
            (
                f"放量大跌 V ≥ {r.drop_volume:g} 且涨幅 < {r.drop:g}",
                {"V": v, "涨幅": change},
                v >= r.drop_volume and change < r.drop,
            ),
            (
                f"上影比例 > {r.shadow:g} 且振幅 > {r.amplitude:g}",
                {"上影比例": upper, "振幅": amplitude},
                span > 0 and upper > r.shadow and amplitude > r.amplitude,
            ),
            (
                f"MACD顶背离：收盘突破前{r.divergence_days}期高点且 DIF 低于高点当日",
                {
                    "收盘": c,
                    "DIF": a["dif"],
                    "前高": peak["closing"],
                    "前高DIF": peak["dif"],
                    "前高日期": peak.get("day"),
                },
                c > peak["closing"] and a["dif"] < peak["dif"],
            ),
        ]
    )
    winner = max(range(2), key=lambda i: r.risk_points[i] if checks[i][2] else -1)
    details = []
    used = 0
    for i, ((reason, values, hit), points) in enumerate(zip(checks, r.risk_points)):
        if not hit:
            continue
        excluded = i < 2 and i != winner
        actual = 0 if excluded else min(points, r.risk_cap - used)
        used += actual
        details.append(
            {
                "reason": reason,
                "values": values,
                "points": points,
                "deduction": actual,
                "note": "乖离取最高"
                if excluded
                else "扣分封顶"
                if actual < points
                else "",
            }
        )
    return used, details


def evaluate(rows: list[dict], r: Rules) -> dict:
    """评价一个已预热窗口。由调用方保证按日升序且成交量有效。"""
    a = rows[-1]
    a["V"] = a["volume"] / fmean(x["volume"] for x in rows[-1 - r.volume_days : -1])
    scores = {}
    details = []
    maxima = r.maxima
    for name, fn in MODULES.items():
        weight = r.weights[name]
        items = fn(rows, r) if weight else []
        for item in items:
            details.append(
                dict(
                    indicator=name,
                    **item,
                    score=item["rawScore"] / maxima[name] * weight,
                    maxScore=item["rawMax"] / maxima[name] * weight,
                )
            )
        scores[name + "Score"] = (
            fsum(x["rawScore"] for x in items) / maxima[name] * weight if weight else 0
        )
    base = fsum(scores.values())
    deduction, reasons = risks(rows, r)
    total = max(0, min(100, base - deduction))
    grade, label = rating(total, r)

    return dict(
        **scores,
        baseScore=base,
        riskScore=deduction,
        totalScore=total,
        grade=grade,
        gradeName=label,
        scoreDetails=details,
        riskDetails=reasons,
    )


def rating(total: float, r: Rules) -> tuple[str, str]:
    """在未四舍五入的最终分上确定评级。"""
    idx = bisect_right(r.grades, total)
    return "FEDCBAS"[idx], ("极弱势", "弱势", "偏弱", "一般", "偏强", "强势", "极强势")[
        idx
    ]


def statistics(scores: list[float | None], r: Rules) -> dict:
    """尾项为当日。任何所需成绩缺失时保留 null，不以零分补齐。"""
    out = {}
    for n in (1, 3, 5, 10):
        out[f"scoreChange{n}d"] = (
            scores[-1] - scores[-1 - n]
            if len(scores) > n and scores[-1] is not None and scores[-1 - n] is not None
            else None
        )
    for n in (5, 10, 20):
        window = scores[-n:]
        ready = len(window) == n and None not in window
        if n == 20:
            out.update(
                scoreMax20d=max(window) if ready else None,
                scoreMin20d=min(window) if ready else None,
            )
        else:
            out[f"scoreAvg{n}d"] = fmean(window) if ready else None
    v = out["scoreChange5d"]
    a, b, c, d = r.trend
    out["trendLabel"] = (
        None
        if v is None
        else "快速走强"
        if v >= d
        else "持续走强"
        if v >= c
        else "快速走弱"
        if v <= a
        else "持续走弱"
        if v <= b
        else "震荡稳定"
    )
    return out

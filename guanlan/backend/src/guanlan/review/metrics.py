"""按同一交易所、数据范围和版本计算广度、资金、负反馈及历史分位。"""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from statistics import mean, median, pstdev

from ..sentiment.promotion import promotions

WEIGHTS = {
    "广度": 15,
    "涨停强度": 20,
    "晋级": 20,
    "赚钱效应": 20,
    "成交": 10,
    "反向风险": 15,
}


def avg(values):
    """缺失值不参与平均，零值保留。"""
    valid = [v for v in values if v is not None]
    return mean(valid) if valid else None


def ranks(items):
    """并列取平均秩，缺项不进入横截面。"""
    values = sorted(x for x in items.values() if x is not None)
    return {
        k: 50 * (bisect_left(values, x) + bisect_right(values, x)) / len(values)
        for k, x in items.items()
        if x is not None
    }


def stage(score, slope, breadth, risk, theme=False, catalyst=False):
    """阈值按反向风险、扩散、斜率的顺序判定，支持相同温度的不同方向。"""
    if None in (score, slope, breadth, risk):
        return "不确定"
    if slope < -3 and (risk >= 60 or breadth < 0.35):
        return "退潮"
    if score >= 80 and breadth >= 0.65 and risk < 50:
        return "高潮"
    if score >= 55 and (slope < 0 or risk >= 55 or breadth < 0.45):
        return "分歧"
    if score >= 65 and slope > 3 and breadth >= 0.55:
        return "主升" if theme else "加速"
    if score >= 45 and breadth >= 0.5 and slope >= 0:
        return "发酵"
    if slope > 0 and breadth >= 0.35:
        return "启动" if theme else "修复"
    if score < 35:
        return ("潜伏" if catalyst else "沉寂") if theme else "冰点"
    return "不确定"


def distribution(rows):
    """以有效涨跌为分母，成交额不把缺失补为零。"""
    values = [r["change_pct"] for r in rows if r.get("change_pct") is not None]
    turnover = [r["turnover"] for r in rows if r.get("turnover") is not None]
    amounts = [r["amount"] for r in rows if r.get("amount") is not None]
    return {
        "valid": len(values),
        "up": sum(x > 0 for x in values),
        "flat": values.count(0),
        "down": sum(x < 0 for x in values),
        "median": median(values) if values else None,
        "above5": sum(x > 0.05 for x in values),
        "below5": sum(x < -0.05 for x in values),
        "volatility": pstdev(values) if len(values) > 1 else None,
        "turnover": median(turnover) if turnover else None,
        "high_turnover": sum(x >= 0.2 for x in turnover) if turnover else None,
        "amount": sum(amounts) if amounts and len(amounts) == len(rows) else None,
    }


def trend(days, bars):
    """只在逐交易日连续的窗口内比较，缺口不压缩。"""
    result = []
    for n in (20, 60):
        paths = [
            [bars.get(d, {}).get(s, {}).get("closing") for d in days[-n:]]
            for s in bars.get(days[-1], {})
        ]
        paths = [p for p in paths if len(p) == n and None not in p]
        result.append(
            {
                "window": n,
                "samples": len(paths),
                "above": avg(p[-1] > mean(p) for p in paths),
                "high": sum(p[-1] == max(p) for p in paths) if paths else None,
                "low": sum(p[-1] == min(p) for p in paths) if paths else None,
            }
        )
    return result


def timeline(days, summaries, pools, bars, mode, weights):
    """计算历史窗口内的温度，分项至少 20 个历史值。降级版本单列，禁止跨版比较。"""
    output = []
    for i, day in enumerate(days):
        summary = (
            summaries.get(day, {})
            if mode == "lightweight"
            else distribution(list(bars.get(day, {}).values()))
        )
        counts = [summary.get(k) for k in ("up", "flat", "down")]
        valid = sum(counts) if None not in counts else None
        breadth = counts[0] / valid if valid else None
        rows = pools.get(day, [])
        sealed = [r for r in rows if r["pool"] == "涨停"]
        failed = [r for r in rows if r["pool"] == "炸板"]
        progress = promotions(pools.get(days[i - 1], []), rows) if i else []
        judged = sum(g["valid"] for g in progress)
        gains = [
            m["change_pct"]
            for g in progress
            for m in g["members"]
            if m["change_pct"] is not None
        ]
        strength = None
        if (
            sealed
            and failed
            and not {r["security_id"] for r in sealed}.intersection(
                r["security_id"] for r in failed
            )
        ):
            strength = len(sealed) / (len(sealed) + len(failed))
        raw = {
            "广度": breadth,
            "涨停强度": strength,
            "晋级": sum(g["advanced"] for g in progress) / judged if judged else None,
            "赚钱效应": avg(gains),
            "成交": summary.get("amount"),
            "反向风险": avg(x >= 0 for x in gains) if gains else None,
        }
        parts = {}
        for key, x in raw.items():
            if x is None:
                continue
            values = [r["raw"][key] for r in output[-250:] if r["raw"][key] is not None]
            if len(values) >= 20:
                parts[key] = 100 * avg((v < x) + 0.5 * (v == x) for v in values)
        version = "、".join(parts)
        score = None
        if "广度" in parts and len(parts) >= 3:
            score = round(
                sum(v * weights[k] for k, v in parts.items())
                / sum(weights[k] for k in parts),
                2,
            )
        recent = output[-3:]
        slope = None
        if (
            score is not None
            and recent
            and all(r["version"] == version and r["score"] is not None for r in recent)
        ):
            slope = (score - recent[0]["score"]) / len(recent)
        risk = 100 - parts["反向风险"] if "反向风险" in parts else None
        state = stage(score, slope, breadth, risk)
        previous = output[-1] if output else {}
        duration = (
            previous.get("duration", 0) + 1
            if state == previous.get("stage") and version == previous.get("version")
            else 1
        )
        output.append(
            {
                "day": day,
                "valid": valid,
                "raw": raw,
                "parts": parts,
                "version": version,
                "score": score,
                "stage": state,
                "duration": duration,
                "slope": slope,
                "risk": risk,
                "previous": previous.get("stage"),
                "short": avg(parts.get(k) for k in ("涨停强度", "晋级", "赚钱效应")),
                "evidence": [f"{k} {v:.1f}" for k, v in parts.items() if v >= 50],
                "counter": [f"{k} {v:.1f}" for k, v in parts.items() if v < 50],
            }
        )
    last = output[-1]
    peers = [
        r
        for r in output[:-1]
        if last["score"] is not None and r["version"] == last["version"]
    ]

    def distance(r):
        return sum((v - r["parts"][k]) ** 2 for k, v in last["parts"].items()) ** 0.5

    similar = [
        {"day": r["day"], "stage": r["stage"], "distance": round(distance(r), 2)}
        for r in sorted(peers, key=distance)[:5]
    ]
    stats = []
    for n in (1, 5, 20):
        window = output[-n - 1 : -1]
        money = [r["raw"]["成交"] for r in window]
        baseline = avg(money) if len(money) == n and None not in money else None
        current = last["raw"]["成交"]
        stats.append(
            {
                "window": n,
                "amount": baseline,
                "change": current / baseline - 1
                if baseline and current is not None
                else None,
                "score": avg(r["score"] for r in window)
                if len(window) == n
                and all(r["version"] == last["version"] for r in window)
                else None,
            }
        )
    return {
        "history": output[-60:],
        "similar": similar,
        "comparison": stats,
        "weights": weights,
    }


def effects(days, pools, bars, events, watched):
    """八组按前交易日冻结，盘中字段只从现有行情取，不从榜单价格外推。"""
    if len(days) < 2:
        return []
    day, prior = days[-1], days[-2]
    fixed = defaultdict(set)
    for row in pools.get(prior, []):
        key, s = row["pool"], row["security_id"]
        fixed[key].add(s)
        if key == "涨停" and row["streak"]:
            fixed["首板" if row["streak"] == 1 else "连板"].add(s)
    if len(days) >= 3:
        for g in promotions(pools.get(days[-3], []), pools.get(prior, [])):
            fixed["断板"].update(
                r["symbol"] for r in g["members"] if r["status"] == "断板"
            )
    for r in events:
        if r["day"] == prior and r["window"] == "单日":
            fixed["龙虎榜"].add(r["symbol"])
            if r["code"] in watched and r.get("watched") and (r["net"] or 0) > 0:
                fixed["关注买榜"].add(r["symbol"])
    now = defaultdict(set)
    quotes = {}
    for r in pools.get(day, []):
        now[r["pool"]].add(r["security_id"])
        if r["change_pct"] is not None:
            quotes[r["security_id"]] = r
    quotes.update(bars.get(day, {}))
    result = []
    for key in ("涨停", "首板", "连板", "炸板", "断板", "龙虎榜", "关注买榜", "强势"):
        symbols = fixed[key]

        def values(field, symbols=symbols):
            return [
                quotes[s][field]
                for s in sorted(symbols)
                if quotes.get(s, {}).get(field) is not None
            ]

        gains, opening, loss = values("change_pct"), values("gap"), values("adverse")
        result.append(
            {
                "name": key,
                "expected": len(symbols),
                "samples": len(gains),
                "opening": avg(opening),
                "high_open": avg(v > 0 for v in opening),
                "close": avg(gains),
                "median": median(gains) if gains else None,
                "positive": avg(v > 0 for v in gains),
                "adverse": min(loss, default=None),
                "sealed": len(now["涨停"] & symbols) if now["涨停"] else None,
                "limit_down": len(now["跌停"] & symbols) if now["跌停"] else None,
                "symbols": sorted(symbols),
            }
        )
    return result


def preferences(days, bars, pools, estimates, tags):
    """披露榜与清单行情维持各自样本边界，按板块、流通市值、估值及波动分组。"""
    day = days[-1]
    data = {r["security_id"]: r for r in pools.get(day, [])}
    data.update(bars.get(day, {}))
    values = {r["symbol"]: r for r in estimates}
    size = ranks(
        {
            s: values.get(s, {}).get("float_cap") or r.get("float_cap")
            for s, r in data.items()
        }
    )
    pe = ranks({s: r["pe"] for s, r in values.items() if (r["pe"] or 0) > 0})
    volatility = {}
    for s in bars.get(day, {}):
        path = [bars.get(d, {}).get(s, {}).get("change_pct") for d in days[-20:]]
        if len(path) == 20 and None not in path:
            volatility[s] = pstdev(path)
    vol = ranks(volatility)
    levels = {
        r["security_id"]: r["streak"] for r in pools.get(day, []) if r["pool"] == "涨停"
    }
    grouped = defaultdict(list)
    for symbol, row in data.items():
        board = (
            "北交所"
            if symbol.startswith("BJ.")
            else "港股"
            if symbol.startswith("HK.")
            else "创业板"
            if symbol.startswith("SZ.3")
            else "科创板"
            if symbol.startswith("SH.68")
            else "主板"
        )
        grouped[board].append(row)
        for field, low, high in (
            (size, "小盘", "大盘"),
            (pe, "低估值", "高估值"),
            (vol, "低波动", "高波动"),
        ):
            if symbol in field:
                grouped[high if field[symbol] >= 50 else low].append(row)
        if levels.get(symbol):
            grouped["高位连板" if levels[symbol] >= 3 else "首板与二板"].append(row)
        if tags.get((day, symbol)):
            grouped["题材样本"].append(row)
    return [
        {
            "group": k,
            "count": len(v),
            "average": avg(r.get("change_pct") for r in v),
            **distribution(v),
        }
        for k, v in grouped.items()
    ]


def ladder_history(days, pools):
    """逐日重建晋级分母，不跨过缺失的榜单，历史均值不含当日。"""
    prior = defaultdict(list)
    for d in days[-21:]:
        position = days.index(d)
        if not position:
            continue
        groups = promotions(pools.get(days[position - 1], []), pools.get(d, []))
        if d == days[-1]:
            for g in groups:
                sample = prior[g["level"]]
                g["mean20"] = avg(sample)
                g["days"] = len(sample)
            return groups
        for g in groups:
            if g["rate"] is not None:
                prior[g["level"]].append(g["rate"])
    return []

"""按披露窗口核对龙虎榜，匿名席位不建立跨事件身份。"""

import re
from collections import Counter, defaultdict
from itertools import combinations
from math import prod
from statistics import median

from .metrics import avg, ranks


def is_interval(event, reason):
    """按实际披露起止日或原因识别多日榜，供个股与席位共用。"""
    start, end = event.get("start_date"), event.get("end_date")
    return bool((start and end and start != end) or re.search(
        r"连续|累计|[二三五十2-9]个交易日", reason or ""
    ))


def anonymous_institution(name: str) -> bool:
    """东财的机构汇总和机构专用均不能跨行归属同一机构。"""
    return name == "机构" or "机构专用" in name


def window_disclosures(source, start):
    """读取同市场、授权窗口内与上榜事件对应的席位，供看板与识别共用。"""
    events = source.read("龙虎榜", start=start)
    keys = {(r["event_id"], r["business_date"], r["security_id"]) for r in events}
    entries = [
        r for r in source.read("席位", start=start)
        if (r["event_id"], r["business_date"], r["symbol"]) in keys
    ]
    return events, entries, disclosures(events, entries)


def disclosures(events, entries):
    """保留双侧排名和原因。无法确认金额或来源身份的行不参与合计。"""
    lookup = {r["event_id"]: r for r in events}
    grouped = {}
    for row in entries:
        event = lookup.get(row["event_id"], {})
        day = row["business_date"]
        reason = event.get("reason") or row["event_id"].split("/")[-1]
        start, end = event.get("start_date"), event.get("end_date")
        multi = is_interval(event, reason)
        window = "区间" if multi else "单日"
        symbol = row["symbol"] or event.get("security_id")
        code = row.get("dept_code")
        name = row.get("dept_name") or "未披露"
        # 99999 可同时用于“沪股通”和“机构”，不能作为营业部主键。
        if code in ("", "-", "0", "--", "99999") or anonymous_institution(name):
            code = None
        identity = ("known", code) if code else ("anonymous", row["identity_key"])
        key = (day, symbol, window, start, end, identity)
        item = grouped.setdefault(
            key,
            {
                "day": day,
                "symbol": symbol,
                "window": window,
                "start": start,
                "end": end,
                "code": code,
                "name": name,
                "reasons": [],
                "details": [],
                "amount": event.get("amount"),
                "buy": row["buy"],
                "sell": row["sell"],
                "net": None,
                "conflict": False,
            },
        )
        if reason not in item["reasons"]:
            item["reasons"].append(reason)
        item["details"].append(
            {k: row[k] for k in ("event_id", "side", "rank", "buy", "sell", "provider")}
        )
    for item in grouped.values():
        # 先按披露事件合并沪市互补方向，再跨原因去重。匿名行各自独立，绝不补零。
        amounts = {}
        for detail in item["details"]:
            pair = detail["buy"], detail["sell"]
            if item["code"] and (item["symbol"] or "").startswith("SH.") and detail["provider"] == "eastmoney":
                key = ("eastmoney", detail["event_id"])
                previous = amounts.get(key, (None, None))
                for old, new in zip(previous, pair, strict=True):
                    if old is not None and new is not None and old != new:
                        item["conflict"] = True
                pair = tuple(old if new is None else new for old, new in zip(previous, pair, strict=True))
            else:
                key = ("row", len(amounts))
            amounts[key] = pair
        if len(set(amounts.values())) > 1:
            item["conflict"] = True
        item["buy"], item["sell"] = next(iter(amounts.values()))
        if item["conflict"]:
            item["buy"] = item["sell"] = None
        elif None not in (item["buy"], item["sell"]):
            item["net"] = round(item["buy"] - item["sell"], 2)
        item["direction"] = (
            "未知"
            if item["net"] is None
            else "净买"
            if item["net"] > 0
            else "净卖"
            if item["net"] < 0
            else "平衡"
        )
        item["share"] = (
            item["buy"] / item["amount"]
            if item["amount"] and item["buy"] is not None
            else None
        )
    return list(grouped.values())


def graph(rows):
    """事件全集按证券和交易日去重，边仅代表共同披露。"""
    daily = defaultdict(dict)
    counts = Counter()
    pairs = defaultdict(list)
    for r in rows:
        if r["window"] == "单日" and r["code"] and r["net"] is not None:
            daily[r["day"], r["symbol"]][r["code"]] = r["net"]
    for (day, symbol), group in daily.items():
        counts.update(group.keys())
        for a, b in combinations(sorted(group), 2):
            direction = (
                "同买"
                if min(group[a], group[b]) > 0
                else "同卖"
                if max(group[a], group[b]) < 0
                else "反向"
                if group[a] * group[b] < 0
                else "中性"
            )
            pairs[a, b].append({"symbol": symbol, "day": day, "direction": direction})
    return [
        {
            "a": a,
            "b": b,
            "count": len(items),
            "events": items,
            "jaccard": len(items) / (counts[a] + counts[b] - len(items)),
            "conditional": len(items) / counts[a],
            "lift": len(items) * len(daily) / (counts[a] * counts[b]),
        }
        for (a, b), items in sorted(pairs.items(), key=lambda p: -len(p[1]))
    ]


def performance(facts, days, bars, positions):
    """按单日净买后的完整开市序列计算上涨比例，缺行情不计入有效样本。"""
    # 严格截断到本版复盘日，只衡量历史净买披露在已到期窗口的表现。
    stats = []
    for period in (1, 3, 5, 10):
        eligible = 0
        results = []
        for row in facts:
            i = positions.get(row["day"])
            if i is None or (row["net"] or 0) <= 0 or i + period >= len(days):
                continue
            eligible += 1
            seq = [
                bars.get(d, {}).get(row["symbol"], {}).get("change_pct")
                for d in days[i + 1 : i + 1 + period]
            ]
            if None not in seq:
                results.append(prod(1 + x for x in seq) - 1)
        stats.append(
            {
                "period": period,
                "eligible": eligible,
                "samples": len(results),
                "mean": avg(results),
                "median": median(results) if results else None,
                "positive": avg(x > 0 for x in results),
            }
        )
    return stats


def profiles(rows, days, pools, bars, themes, window):
    """按当日可见样本构建十三类观察指标。未知条件不进入分母。"""
    by_seat = defaultdict(list)
    institutions = set()
    for r in rows:
        if r["window"] != "单日" or r["net"] is None:
            continue
        if "机构专用" in r["name"] and r["net"] > 0:
            institutions.add((r["day"], r["symbol"]))
        if r["code"]:
            by_seat[r["code"]].append(r)
    positions = {d: i for i, d in enumerate(days)}
    heights = {
        d: {r["security_id"]: r["streak"] for r in seq if r["pool"] == "涨停"}
        for d, seq in pools.items()
    }
    leaders = {
        d: max((n or 0 for n in levels.values()), default=0)
        for d, levels in heights.items()
    }
    capacities = {
        d: ranks({s: r["amount"] for s, r in data.items()}) for d, data in bars.items()
    }

    def measure(facts, dates):
        selected = [r for r in facts if r["day"] in dates and r["net"] > 0]
        checks = {
            key: []
            for key in (
                "首板",
                "二板",
                "高位接力",
                "高度核心",
                "趋势容量",
                "低位参与",
                "反包",
                "弱转强",
                "短窗再见卖榜",
                "多日参与",
                "双向",
                "机构同向",
            )
        }
        labels = Counter()
        for row in selected:
            d, s = row["day"], row["symbol"]
            i = positions[d]
            h = heights.get(d, {}).get(s)
            prev = days[i - 1] if i else None
            path = [
                bars.get(t, {}).get(s, {}).get("closing")
                for t in days[max(0, i - 19) : i + 1]
            ]
            complete = len(path) == 20 and None not in path
            cap = capacities.get(d, {}).get(s)
            for k, v in {
                "首板": h == 1 if h else None,
                "二板": h == 2 if h else None,
                "高位接力": h >= 3 if h else None,
                "高度核心": h == leaders[d] if h else None,
                "趋势容量": cap >= 80 and path[-1] > avg(path)
                if complete and cap is not None
                else None,
                "低位参与": path[-1] <= sorted(path)[4] if complete else None,
                "反包": s in heights.get(days[i - 2], {})
                and s not in heights.get(prev, {})
                if h and i >= 2 and prev in heights
                else None,
                "弱转强": any(
                    x["pool"] == "炸板" and x["security_id"] == s for x in pools[prev]
                )
                if h and prev in pools
                else None,
                "短窗再见卖榜": any(
                    x["symbol"] == s
                    and x["net"] < 0
                    and x["day"] in days[i + 1 : i + 4]
                    for x in facts
                )
                if i + 3 < len(days)
                else None,
                "多日参与": any(x["symbol"] == s and x["day"] < d for x in selected),
                "双向": min(row["buy"], row["sell"]) > 0,
                "机构同向": (d, s) in institutions,
            }.items():
                checks[k].append(v)
            for label in themes.get((d, s), []):
                labels[label] += 1 / len(themes[d, s])
        stats = []
        for k, seq in checks.items():
            known = [v for v in seq if v is not None]
            stats.append(
                {
                    "name": k,
                    "hits": sum(known),
                    "samples": len(known),
                    "value": avg(known),
                }
            )
        stats.append(
            {
                "name": "题材集中",
                "hits": None,
                "samples": round(labels.total()),
                "value": sum((v / labels.total()) ** 2 for v in labels.values())
                if labels
                else None,
            }
        )
        return stats

    reports = []
    for code, facts in by_seat.items():
        chosen = [r for r in facts if r["day"] in days[-window:]]
        if not chosen:
            continue
        recent = measure(facts, days[-20:])
        baseline = {r["name"]: r for r in measure(facts, days[-140:-20])}
        for stat in recent:
            old = baseline.get(stat["name"], {})
            stat["previous"] = old.get("value")
            stat["prior_samples"] = old.get("samples", 0)
            stat["delta"] = (
                stat["value"] - stat["previous"]
                if None not in (stat["value"], stat["previous"])
                else None
            )
        net = [x["net"] for x in chosen]
        reports.append(
            {
                "code": code,
                "name": chosen[-1]["name"],
                "days": len({r["day"] for r in chosen}),
                "count": len(chosen),
                "buy": sum(r["buy"] for r in chosen),
                "sell": sum(r["sell"] for r in chosen),
                "net": sum(net),
                "mean": avg(net),
                "median": median(net),
                "max": max(net),
                "styles": measure(facts, days[-window:]),
                "drift": recent,
                "history": chosen,
                "performance": performance(chosen,days,bars,positions),
            }
        )
    for name in {s["name"] for row in reports for s in row["styles"]}:
        items = {
            p["code"]: s for p in reports for s in p["styles"] if s["name"] == name
        }
        percentiles = ranks(
            {code: s["value"] for code, s in items.items() if s["samples"] >= 20}
        )
        for code, s in items.items():
            s["rank"] = percentiles.get(code)
    return sorted(reports, key=lambda r: -r["net"])

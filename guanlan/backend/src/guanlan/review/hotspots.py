"""以当时成分构造题材和个股截面，按可用维度隔离排名，不将转载当作多条证据。"""

import re
from collections import defaultdict
from datetime import date
from itertools import groupby

from .metrics import avg, ranks, stage

THEME = {
    "价格": 20,
    "涨停": 20,
    "成交": 15,
    "连板": 15,
    "广度": 10,
    "催化": 10,
    "席位": 10,
}
STOCK = {
    "人气": 15,
    "价格": 15,
    "成交": 15,
    "题材": 15,
    "消息": 10,
    "席位": 15,
    "机构": 5,
    "速度": 10,
}


def messages(rows):
    """相同主体、原始发布者和标准化摘要折叠；保留可回溯的每个出处。"""
    result = {}
    for r in rows:
        title = r.get("title") or ""
        if not title:
            continue
        key = (r["symbol"], r.get("publisher"), re.sub(r"\s+|^转载[:：]?", "", title))
        item = result.setdefault(
            key,
            {
                "symbol": r["symbol"],
                "title": title,
                "day": r["day"],
                "category": r["category"],
                "opposite": bool(re.search("澄清|否认|未涉及|风险|取消|延期", title)),
                "sources": [],
            },
        )
        item["day"] = min(item["day"], r["day"])
        item["sources"].append({"url": r.get("url"), "provider": r["provider"]})
    return list(result.values())


def score(items, weights):
    """按同时可用的分量归一。版本内取百分位，不同版本各自排名。"""
    parts = {
        k: ranks({name: r["raw"].get(k) for name, r in items.items()}) for k in weights
    }
    for name, row in items.items():
        values = {k: col[name] for k, col in parts.items() if name in col}
        row["parts"] = values
        row["version"] = "、".join(values) or "无数据"
        row["score"] = (
            round(
                sum(weights[k] * v for k, v in values.items())
                / sum(weights[k] for k in values),
                2,
            )
            if len(values) >= 2
            else None
        )
    ordered = sorted(
        items.values(), key=lambda r: (r["version"], -(r["score"] or 0), r["key"])
    )
    for _, group in groupby(ordered, key=lambda r: r["version"]):
        group = list(group)
        for index, row in enumerate(group, 1):
            row["rank"] = index if row["score"] is not None else None
            row["top"] = index / len(group) if row["rank"] else None
    return ordered


def memberships(source, days, symbols):
    """成分有效期为左闭右开，快照型板块只用当天记录。"""
    result = defaultdict(set)
    for r in source.read("历史成分", start=date.min):
        s = r["security_id"]
        if s not in symbols:
            continue
        for day in days:
            if (
                r["valid_from"] <= day
                and (not r["valid_to"] or day < r["valid_to"])
                and (not r["extra"].get("observation_only") or day == r["valid_from"])
            ):
                result[day, s].add(r["group_id"])
    if source.market != "HK":
        for ds in ("行业成员", "概念成员"):
            for r in source.read(
                ds,
                market="SH",
                start=days[-20:][0],
                fields="business_date,provider,subject,record_id",
            ):
                s = source.market + "." + str(r["record_id"]).zfill(6)
                if s in symbols:
                    result[r["business_date"], s].add(r["subject"])
    return {k: sorted(v) for k, v in result.items()}


def radar(
    days,
    pools,
    bars,
    disclosures,
    ranks_by_day,
    hot,
    membership,
    evidence,
    *,
    theme_weights=None,
    stock_weights=None,
):
    """逐日生成题材强度、动态角色及个股热度。速度只使用上一日基础分。"""
    history = defaultdict(list)
    stocks = defaultdict(list)
    daily = defaultdict(list)
    news = defaultdict(list)
    for r in disclosures:
        if r["window"] == "单日":
            daily[r["day"]].append(r)
    for r in evidence:
        news[r["day"]].append(r)
    for di, d in enumerate(days[-20:]):
        yesterday = days[-20:][di - 1] if di else None
        quotes = {r["security_id"]: r for r in pools.get(d, [])}
        quotes.update(bars.get(d, {}))
        sealed = {r["security_id"]: r for r in pools.get(d, []) if r["pool"] == "涨停"}
        attention = {
            r["object_id"]: -r["rank"]
            for r in hot.get(d, [])
            if r["rank"] and r["object_id"]
        }
        flows = defaultdict(float)
        institutions = set()
        for r in daily[d]:
            if r["net"] is not None and r["code"]:
                flows[r["symbol"]] += r["net"]
            if "机构专用" in r["name"]:
                institutions.add(r["symbol"])
        counts = defaultdict(int)
        for r in news[d]:
            counts[r["symbol"]] += 1
        symbols = sorted(
            set(quotes) | set(attention) | set(flows) | set(counts) | institutions
        )
        names = {r["theme_name"]: r["theme_id"] for r in ranks_by_day.get(d, [])}
        official = {r["theme_id"]: r for r in ranks_by_day.get(d, [])}
        groups = defaultdict(list)
        tags = {}
        for s in symbols:
            tags[s] = sorted({names.get(t, t) for t in membership.get((d, s), [])})
            for t in tags[s]:
                groups[t].append(s)
        themes = {}
        for key in sorted(set(official) | set(groups)):
            ref = official.get(key, {})
            members = groups[key]
            priced = [
                quotes[s]["change_pct"]
                for s in members
                if s in quotes and quotes[s].get("change_pct") is not None
            ]
            amount = [
                quotes[s]["amount"]
                for s in members
                if s in quotes and quotes[s].get("amount") is not None
            ]
            rising, falling = ref.get("rising"), ref.get("falling")
            breadth = (
                rising / (rising + falling)
                if None not in (rising, falling) and rising + falling
                else avg(x > 0 for x in priced)
            )
            n = sum(s in sealed for s in members)
            themes[key] = {
                "day": d,
                "key": key,
                "name": ref.get("theme_name", key),
                "members": members,
                "raw": {
                    "价格": ref.get("change_ratio") if ref else avg(priced),
                    "涨停": n / len(members) if members and sealed else None,
                    "成交": sum(amount) if amount else None,
                    "连板": max(
                        (sealed[s]["streak"] or 0 for s in members if s in sealed),
                        default=None,
                    ),
                    "广度": breadth,
                    "催化": sum(counts[s] for s in members)
                    if news[d] and members
                    else None,
                    "席位": sum(flows[s] / len(tags[s]) for s in members if s in flows)
                    if any(s in flows for s in members)
                    else None,
                },
            }
        for r in score(themes, theme_weights or THEME):
            prior = history[r["key"]][-1] if history[r["key"]] else None
            delta = (
                r["score"] - prior["score"]
                if prior
                and prior["day"] == yesterday
                and prior["version"] == r["version"]
                and r["score"] is not None
                else None
            )
            breadth = r["raw"]["广度"]
            r["delta"] = delta
            r["stage"] = stage(
                r["score"],
                delta,
                breadth,
                100 * (1 - breadth) if breadth is not None else None,
                True,
                r["raw"]["催化"],
            )
            r["duration"] = (
                prior["duration"] + 1
                if prior and prior["day"] == yesterday and prior["stage"] == r["stage"]
                else 1
            )
            history[r["key"]].append(r)
        active = {}
        capacities = ranks({k: v.get("amount") for k, v in quotes.items()})
        highest = max((r["streak"] or 0 for r in sealed.values()), default=0)
        for s in symbols:
            q = quotes.get(s, {})
            level = sealed.get(s, {}).get("streak")
            prior = stocks[s][-1] if stocks[s] else None
            strongest = max((themes[k]["raw"]["连板"] or 0 for k in tags[s]), default=0)
            roles = []
            if level and level == strongest:
                roles.append("高度核心")
            if level and level == highest:
                roles.append("空间板")
            if capacities.get(s, 0) >= 80:
                roles.append("容量中军")
            if level == 1:
                roles.append("补涨" if strongest > 1 else "先锋")
            if (
                level
                and prior
                and prior["day"] == yesterday
                and di >= 2
                and not prior["level"]
                and len(stocks[s]) >= 2
                and stocks[s][-2]["day"] == days[-20:][di - 2]
                and stocks[s][-2]["level"]
            ):
                roles.append("反包")
            if (
                len(stocks[s]) >= 2
                and di >= 2
                and stocks[s][-2]["day"] == days[-20:][di - 2]
                and all((x["raw"]["价格"] or 0) > 0 for x in stocks[s][-2:])
                and (q.get("change_pct") or 0) > 0
            ):
                roles.append("趋势核心")
            if tags[s] and not roles:
                roles.append(
                    "高风险后排" if (q.get("change_pct") or 0) < -0.05 else "跟风"
                )
            active[s] = {
                "key": s,
                "day": d,
                "themes": tags[s],
                "roles": roles,
                "level": level,
                "raw": {
                    "人气": attention.get(s),
                    "价格": q.get("change_pct"),
                    "成交": q.get("amount"),
                    "题材": avg(themes[t]["score"] for t in tags[s]),
                    "消息": counts.get(s),
                    "席位": flows.get(s),
                    "机构": 1 if s in institutions else None,
                },
            }
        for r in score(active, stock_weights or STOCK):
            prior = stocks[r["key"]][-1] if stocks[r["key"]] else None
            r["base"], r["base_version"] = r["score"], r["version"]
            if (
                prior
                and prior["day"] == yesterday
                and prior["base_version"] == r["version"]
                and r["base"] is not None
            ):
                r["raw"]["速度"] = r["base"] - prior["base"]
        for r in score(active, stock_weights or STOCK):
            stocks[r["key"]].append(r)

    def latest(series):
        return [
            dict(
                seq[-1],
                history=[
                    {k: v for k, v in r.items() if k not in ("members", "parts")}
                    for r in seq
                ],
            )
            for seq in series.values()
            if seq[-1]["day"] == days[-1]
        ]

    current_themes, current_stocks = latest(history), latest(stocks)
    for result in (current_themes, current_stocks):
        result.sort(key=lambda r: (r["version"], r["rank"] or 10**9, r["key"]))
    return current_themes, current_stocks

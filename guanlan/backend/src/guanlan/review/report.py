"""组合单个交易日的可见事实。复盘、筛选和回放均使用这份相同输出。"""

from collections import Counter, defaultdict
from datetime import date

from .hotspots import memberships, messages, radar
from .metrics import (
    WEIGHTS,
    distribution,
    effects,
    ladder_history,
    preferences,
    timeline,
    trend,
)
from .seats import disclosures, graph, profiles
from .source import Source


def by_day(rows):
    """保留同日多个披露和来源，禁止用未来观测倒填。"""
    result = defaultdict(list)
    for row in rows:
        result[row["business_date"]].append(row)
    return result


def rotation(rows, tags, days):
    """同一笔净额按当日标签均分，前后各五个交易日互不重叠。"""
    totals = defaultdict(lambda: [0, 0])
    for r in rows:
        if (
            r["window"] != "单日"
            or not r["code"]
            or r["net"] is None
            or r["day"] not in days[-10:]
        ):
            continue
        names = tags.get((r["day"], r["symbol"])) or ["未分类"]
        for name in names:
            totals[name][int(r["day"] in days[-5:])] += r["net"] / len(names)
    return [
        {
            "name": key,
            "previous": a if len(days) >= 10 else None,
            "current": b,
            "change": b - a if len(days) >= 10 else None,
        }
        for key, (a, b) in sorted(totals.items(), key=lambda x: -x[1][1])
    ]


def warnings(rows, days, profiles, watches, rotation):
    """站内提醒保留席位、策略版本和判定依据，不从榜单推断实际持仓。"""
    alerts = []
    for code, rule in watches.items():
        recent = [
            r
            for r in rows
            if r["code"] == code and r["day"] in days[-5:] and r["window"] == "单日"
        ]
        for row in recent:
            if (
                row["day"] != days[-1]
                or row["net"] is None
                or abs(row["net"]) < rule["threshold"]
            ):
                continue
            peers = [
                r
                for r in rows
                if r["day"] == row["day"]
                and r["symbol"] == row["symbol"]
                and r["window"] == "单日"
                and r["code"]
                and r["code"] != code
                and r["net"] is not None
            ]
            reasons = ["关注上榜"]
            if rule["threshold"]:
                reasons.append("达到阈值")
            if peers:
                reasons.append("多人共现")
            if any(r["net"] * row["net"] < 0 for r in peers):
                reasons.append("反向")
            if any(
                r["symbol"] == row["symbol"] and r["day"] < row["day"] for r in recent
            ):
                reasons.append("五日重复")
            if not any(r["code"] == code and r["day"] < row["day"] for r in rows):
                reasons.append("窗口新活跃")
            if any(
                abs(s["delta"] or 0) >= 0.25
                and min(s["samples"], s["prior_samples"]) >= 20
                for p in profiles
                if p["code"] == code
                for s in p["drift"]
            ):
                reasons.append("风格变化")
            if any(
                r["previous"] is not None
                and r["previous"] * r["current"] < 0
                and r["name"] in row["themes"]
                for r in rotation
            ):
                reasons.append("题材净额转向")
            alerts.append(
                {
                    "code": code,
                    "rule": rule["id"],
                    "symbol": row["symbol"],
                    "net": row["net"],
                    "reasons": reasons,
                }
            )
    return alerts


def build(db, spec, records):
    """生成冻结报告。完整市场资料不足只返回覆盖缺口，不降为自选或公开榜单。"""
    market, day, mode = spec.market, spec.day, spec.mode
    source = Source(db, market, day)
    days = source.days
    full = mode == "full"
    required = days[-60:]
    cohorts = source.universe(required) if full else {}
    selection = set(spec.symbols) if mode == "pool" else cohorts.get(day)
    requested = set().union(*cohorts.values()) if full else selection
    bars = source.bars(requested, full) if requested else {}
    gaps = []
    if source.coverage.get("日线", {}).get("basis"):
        gaps.append(source.coverage["日线"]["basis"])
    if source.open is not True:
        gaps.append(
            "休市" if source.open is False else "缺交易日历，无法验证跨日连续性"
        )
    if full:
        totals = {
            r["business_date"]: r["total"]
            for r in source.read("市场汇总", start=required[0])
            if r["universe_id"] == market + "_ALL"
        }
        if any(not members for members in cohorts.values()):
            gaps.append("缺少时点证券名录")
        if any(totals.get(d) != len(cohorts[d]) for d in required):
            gaps.append("历史名录与市场汇总未完成逐日对账")
        if len(required) < 60:
            gaps.append("历史交易日历不足 60 日")
    statuses = defaultdict(dict)
    if requested:
        for row in source.facts(
            "交易状态", requested, required[0], "suspended", full=full
        ):
            statuses[row["day"]][row["symbol"]] = row["suspended"]
    history_missing = 0
    unknown_status = 0
    for d in required:
        members = cohorts.get(d, selection or set())
        for symbol in list(bars.get(d, {})):
            if symbol not in members or statuses[d].get(symbol):
                del bars[d][symbol]
        if full:
            unknown_status += sum(statuses[d].get(s) is None for s in members)
            if d != day:
                history_missing += sum(
                    not statuses[d].get(s)
                    and bars.get(d, {}).get(s, {}).get("change_pct") is None
                    for s in members
                )
    if unknown_status:
        gaps.append(f"{unknown_status} 条交易状态缺失")
    if history_missing:
        gaps.append("历史日线未覆盖完整分析窗口")
    suspended = {s for s in selection or () if statuses[day].get(s)}
    valid = {s for s, r in bars.get(day, {}).items() if r["change_pct"] is not None}
    missing = sorted((selection or set()) - valid - suspended)
    if missing:
        gaps.append(f"{len(missing)} 只证券缺少有效日线或涨跌幅")
    budget = {
        "expected": len(selection) if selection is not None else None,
        "valid": len(valid),
        "suspended": len(suspended),
        "missing": missing,
        "estimated_rows": len(missing) + history_missing + unknown_status,
    }
    header = {
        "spec": spec.model_dump(mode="json"),
        "version": "G2-v1",
        "budget": budget,
        "gaps": gaps,
        "coverage": source.coverage,
        "first": days[0],
        "sessions": len(days),
    }
    if full and gaps:
        return {**header, "blocked": True}

    def selected(r):
        if full:
            return r["security_id"] in cohorts.get(r["business_date"], set())
        return selection is None or r["security_id"] in selection

    pools = (
        by_day(r for r in source.read("六类池") if selected(r))
        if market != "HK"
        else {}
    )
    summaries = (
        {
            r["business_date"]: r
            for r in source.read("市场汇总")
            if r["universe_id"] == market + "_ALL"
        }
        if mode == "lightweight"
        else {}
    )
    if selection is None:
        summary = summaries.get(day, {})
        counts = [summary.get(k) for k in ("up", "flat", "down")]
        budget.update(
            expected=summary.get("total"),
            valid=sum(counts) if None not in counts else None,
            suspended=summary.get("suspended"),
        )
        if not summary:
            gaps.append("当日市场汇总待补")
    else:
        summary = distribution(list(bars.get(day, {}).values()))
    weights = spec.weights or WEIGHTS
    cycle = timeline(days, summaries, pools, bars, mode, weights)
    today = cycle["history"][-1]
    if today["score"] is None:
        gaps.append("同口径分项不足或可比历史不足 20 日")
    events = [r for r in source.read("龙虎榜") if selected(r)] if market != "HK" else []
    seats = disclosures(events, source.read("席位")) if market != "HK" else []
    seats = [
        r
        for r in seats
        if r["symbol"]
        and (
            selection is None
            or r["symbol"] in (cohorts.get(r["day"], set()) if full else selection)
        )
    ]
    if market != "HK" and not any(r["business_date"] == day for r in events):
        gaps.append("龙虎榜无可见披露")
    hot = by_day(
        r
        for r in source.read("热榜", start=days[-20:][0])
        if r["object_id"]
        and r["object_id"].startswith(market + ".")
        and (selection is None or r["object_id"] in selection)
    )
    universe = {r["symbol"] for r in seats} | {
        r["security_id"] for seq in pools.values() for r in seq
    }
    universe.update(
        r["object_id"] for seq in hot.values() for r in seq if r["object_id"]
    )
    universe.update(selection or [])
    labels = memberships(source, days, universe)
    official = (
        by_day(source.read("热门题材榜", market="SH", start=days[-20:][0]))
        if market != "HK" and selection is None
        else {}
    )
    if not hot.get(day):
        gaps.append("人气缺失，按剩余分项单列")
    news = messages(
        [
            {
                "symbol": r["security_id"],
                "day": r["business_date"],
                "title": r["title"],
                "category": r["category"],
                "provider": r["provider"],
                "publisher": r["extra"].get("publisher"),
                "url": r["url"],
            }
            for r in source.read("事件索引", start=days[-20:][0])
            if selected(r) and r["business_date"] <= day
        ]
    )
    if not hot.get(day) and selection is not None:
        gaps.append("未将榜外证券计为零热度")
    for row in pools.get(day, []):
        if row["reason"]:
            news.append(
                {
                    "symbol": row["security_id"],
                    "day": day,
                    "title": row["reason"],
                    "category": "第三方市场归因",
                    "opposite": False,
                    "sources": [{"provider": row["provider"]}],
                }
            )
    calendar = [
        r
        for r in records
        if r["kind"] == "event"
        and r["active"]
        and (
            not r["symbol"]
            or (
                r["symbol"].startswith(market + ".")
                and (selection is None or r["symbol"] in selection)
            )
        )
    ]
    for r in calendar:
        if r["symbol"]:
            news.append(
                {
                    "symbol": r["symbol"],
                    "day": date.fromisoformat(r["known"]),
                    "category": r["status"],
                    "title": r["label"],
                    "opposite": r["status"] in ("取消", "延期", "澄清"),
                    "sources": [{"url": r["url"], "provider": "个人登记"}],
                }
            )
    watches = {r["label"]: r for r in records if r["kind"] == "watch" and r["active"]}
    aliases = {r["label"]: r for r in records if r["kind"] == "tag" and r["active"]}
    for row in seats:
        tag = aliases.get(row["code"])
        row["tag"] = tag["group"] if tag and str(row["day"]) >= tag["known"] else None
        row["themes"] = labels.get((row["day"], row["symbol"]), [])
        row["watched"] = (
            row["code"] in watches and str(row["day"]) >= watches[row["code"]]["known"]
        )
    themes, stocks = radar(
        days,
        pools,
        bars,
        seats,
        official,
        hot,
        labels,
        news,
        theme_weights=spec.theme_weights,
        stock_weights=spec.stock_weights,
    )
    people = profiles(seats, days, pools, bars, labels, spec.window)
    for person in people:
        person["alias"] = aliases.get(person["code"], {}).get("text")
        person["tag"] = aliases.get(person["code"], {}).get("group")
    flows = rotation(seats, labels, days)
    alerts = warnings(seats, days, people, watches, flows)
    auctions = source.auctions(selection) if selection else []
    if not any(r["day"] == day for r in auctions):
        gaps.append("无可验证的当日竞价快照")
    current = [r for r in seats if r["day"] == day]
    events_today = [
        {
            k: r[k]
            for k in (
                "event_id",
                "security_id",
                "reason",
                "start_date",
                "end_date",
                "amount",
                "net",
                "provider",
            )
        }
        for r in events
        if r["business_date"] == day
    ]
    by_symbol = {r["key"]: r for r in stocks}
    for row in current:
        stock = by_symbol.get(row["symbol"], {})
        row["roles"] = stock.get("roles", [])
        row["level"] = stock.get("level")
    estimates = (
        source.facts("估值", selection, day, "float_cap,pe,basis", full=full)
        if selection
        else []
    )
    risks = feedback(days, pools, bars)
    today_labels = {r["key"]: r["name"] for r in themes}
    pool_facts = defaultdict(list)
    for entry in pools.get(day, []):
        pool_facts[entry["security_id"]].append(entry)
    for item in stocks:
        item["theme_names"] = [today_labels.get(t, t) for t in item["themes"]]
        item["facts"] = [
            {
                "pool": r["pool"],
                "provider": r["provider"],
                "industry": r["industry"],
                "break_count": r["break_count"],
                "first": r["first_seal"],
                "last": r["last_seal"],
                "seal": r["seal_amount"],
            }
            for r in pool_facts[item["key"]]
        ]
    recent = set(days[-spec.window :])
    earlier = Counter(
        (r["code"], r["symbol"])
        for r in seats
        if r["code"] and r["day"] < day and r["day"] in recent and r["window"] == "单日"
    )
    for row in current:
        row["previous_count"] = (
            earlier[row["code"], row["symbol"]] if row["code"] else None
        )
    blocked = source.open is False
    money = []
    total = summary.get("amount")
    for key, subset in (
        ("涨停", {r["security_id"] for r in pools.get(day, []) if r["pool"] == "涨停"}),
        ("高度核心", {r["key"] for r in stocks if "高度核心" in r["roles"]}),
        (
            "热门题材",
            {s for t in themes if t["rank"] and t["top"] <= 0.2 for s in t["members"]},
        ),
    ):
        values = [
            by_symbol.get(s, {}).get("raw", {}).get("成交") for s in sorted(subset)
        ]
        amount = sum(values) if values and None not in values else None
        money.append(
            {
                "group": key,
                "samples": len(values),
                "amount": amount,
                "share": amount / total if total and amount is not None else None,
            }
        )
    if selection and len(days) >= 2:
        margin = by_day(
            r
            for r in source.read("两融", start=days[-2])
            if r["security_id"] in selection and r["margin_balance"] is not None
        )
        last, now = (
            {r["security_id"]: r["margin_balance"] for r in margin.get(d, [])}
            for d in days[-2:]
        )
        common = last.keys() & now.keys()
        money.append(
            {
                "group": "同样本融资余额变化",
                "samples": len(common),
                "amount": sum(now[s] - last[s] for s in sorted(common))
                if common
                else None,
                "share": None,
            }
        )

    return {
        **header,
        "blocked": blocked,
        "summary": {
            k: summary.get(k)
            for k in (
                "up",
                "flat",
                "down",
                "amount",
                "median",
                "above5",
                "below5",
                "turnover",
                "high_turnover",
                "volatility",
            )
        },
        "cycle": cycle,
        "trend": trend(days, bars),
        "money": money,
        "preferences": preferences(days, bars, pools, estimates, labels),
        "ladder": ladder_history(days, pools),
        "auctions": auctions,
        "effects": effects(days, pools, bars, seats, watches),
        "risks": risks,
        "themes": themes,
        "stocks": stocks,
        "evidence": news,
        "calendar": calendar,
        "seats": current,
        "events": events_today,
        "profiles": people,
        "rotation": flows,
        "graph": graph([r for r in seats if r["day"] in days[-spec.window :]]),
        "alerts": alerts,
        "stage": today["stage"],
        "dates": days[-60:],
    }


def feedback(days, pools, bars):
    """仅使用有对应事实支持的风险标签，明确列出命中证券。"""
    day = days[-1]
    prior = pools.get(days[-2], []) if len(days) > 1 else []
    flags = defaultdict(set)
    now = defaultdict(set)
    for r in pools.get(day, []):
        s = r["security_id"]
        now[r["pool"]].add(s)
        if r["pool"] == "炸板" and (r["change_pct"] or 0) < 0:
            flags["炸板回落"].add(s)
    for r in prior:
        s = r["security_id"]
        if s in now["跌停"]:
            if r["pool"] == "跌停":
                flags["连续跌停"].add(s)
            if r["pool"] == "强势":
                flags["强势股转跌停"].add(s)
            if r["pool"] == "涨停" and (r["streak"] or 0) > 1:
                flags["连板转跌停"].add(s)
        if (
            r["pool"] == "涨停"
            and (r["streak"] or 0) >= 3
            and s in now["炸板"] | now["跌停"]
        ):
            flags["高位断板"].add(s)
    for s, r in bars.get(day, {}).items():
        if (r.get("gap") or 0) > 0 and (r["change_pct"] or 0) < 0:
            flags["高开低走"].add(s)
        if (r.get("adverse") or 0) <= -0.08:
            flags["最大不利波动达 8%"].add(s)
    return [{"name": k, "symbols": sorted(v)} for k, v in sorted(flags.items())]

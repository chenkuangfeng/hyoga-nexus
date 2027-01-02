"""龙虎榜看板按日绑定席位标注和涨停形态。只统计可核验的单日披露。"""

from collections import defaultdict
from datetime import date

from ..market.names import security_names
from ..review.seats import disclosures, is_interval, performance


def institution_stocks(seats, names):
    """匿名机构仅统计单日榜出现天数，买卖榜分别去重，不能跨行拼接金额。"""
    grouped = defaultdict(lambda: {"buy": set(), "sell": set()})
    for row in seats:
        if row["window"] != "单日" or "机构专用" not in row["name"] or row["conflict"]:
            continue
        for detail in row["details"]:
            if detail["side"] in ("buy", "sell"):
                grouped[row["symbol"]][detail["side"]].add(row["day"])
    result = []
    for symbol, sides in grouped.items():
        dates = sides["buy"] | sides["sell"]
        result.append(dict(symbol=symbol, name=names.get(symbol), day=max(dates),
                           active=len(dates), buy_days=len(sides["buy"]), sell_days=len(sides["sell"])))
    return sorted(result, key=lambda r: (-r["active"], -r["day"].toordinal(), r["symbol"]))


def profiles(records, days):
    """按单日榜可识别席位统计活跃分，方向只使用可核验净额。"""
    groups = defaultdict(list)
    for row in records:
        if row["code"]:
            groups[row["code"]].append(row)
    result = []
    for code, rows in groups.items():
        last = max(rows, key=lambda r: r["day"])
        active = len({r["day"] for r in rows})
        stocks = len({r["symbol"] for r in rows})
        known = [r["net"] for r in rows if r["net"] is not None]
        buys = sum(n > 0 for n in known)
        direction = "方向样本不足"
        if len(known) >= 3:
            if buys / len(known) >= 0.65:
                direction = "偏净买"
            elif sum(n < 0 for n in known) / len(known) >= 0.65:
                direction = "偏净卖"
            else:
                direction = "方向均衡"
        styles = []
        if len(rows) >= 5:
            repeated = 1 - stocks / len(rows)
            if repeated >= 0.4:
                styles.append("重复参与")
            elif repeated <= 0.1:
                styles.append("多股分散")
        # 仅在涨停且能核实净买入的样本内描述板型。
        boards = [r["streak"] for r in rows if (r["net"] or 0) > 0 and r.get("streak")]
        if len(boards) >= 3:
            first = boards.count(1) / len(boards)
            if first >= 0.65:
                styles.append("首板为主")
            elif first <= 0.35:
                styles.append("连板为主")
        score = round(
            50 * active / days + 30 * min(stocks / 10, 1) + 20 * min(len(rows) / 20, 1)
        )
        recent = {}
        for row in sorted(rows, key=lambda r: r["day"], reverse=True):
            recent.setdefault(row["symbol"], {
                "symbol": row["symbol"], "name": row.get("stock_name"), "day": row["day"],
                "net": row["net"],
            })
            if len(recent) == 3:
                break
        result.append(
            {
                "recent": list(recent.values()),
                "code": code,
                "name": last["name"],
                "label": last["label"],
                "day": last["day"],
                "active": active,
                "stocks": stocks,
                "count": len(rows),
                "known": len(known),
                "buys": buys,
                "direction": direction,
                "styles": styles,
                "boards": len(boards),
                "score": score,
            }
        )
    return sorted(result, key=lambda r: (-r["score"], -r["active"], -r["stocks"], r["code"]))


def snapshot(source, start, requested=None, *, with_performance=False):
    """按代码和日期区间解析人工标注，保留原始证据及缺口。"""
    events = source.read("龙虎榜", start=start)
    entries = source.read("席位", start=start)
    keys = {(r["event_id"], r["business_date"], r["security_id"]) for r in events}
    seats = disclosures(
        events,
        [
            r
            for r in entries
            if (r["event_id"], r["business_date"], r["symbol"]) in keys
        ],
    )
    labels = defaultdict(list)
    for alias in source.db.execute(
        """SELECT code,since,until_day,label,evidence FROM dragon_alias
            WHERE since<=%s AND until_day>=%s ORDER BY since DESC""",
        (source.day, start),
    ):
        labels[alias["code"]].append(alias)
    names = security_names(source.db, list({r["security_id"] for r in events}))
    pool_rows = source.classified_pools(start=start)
    sectors = {
        (r["business_date"], r["security_id"]): r["industry"]
        for r in pool_rows
        if r.get("industry")
    }
    pools = {
        (r["business_date"], r["security_id"]): r
        for r in pool_rows
        if r["pool"] == "涨停"
    }
    result, partial = [], []
    codes = {}
    for row in seats:
        for detail in row["details"]:
            codes[
                detail["event_id"],
                detail["side"],
                detail["rank"],
                row["symbol"],
                row["day"],
            ] = row["code"]
        if (
            row["window"] != "单日"
            or row["conflict"]
            or (row["net"] is None and not row["code"])
        ):
            continue
        alias = next(
            (
                a
                for a in labels[row["code"]]
                if a["since"] <= row["day"] <= a["until_day"]
            ),
            {},
        )
        item = pools.get((row["day"], row["symbol"]), {})
        (result if row["net"] is not None else partial).append(
            dict(
                {
                    k: row[k]
                    for k in (
                        "day",
                        "name",
                        "net",
                        "symbol",
                        "code",
                        "buy",
                        "sell",
                        "reasons",
                    )
                },
                label=alias.get("label"),
                evidence=alias.get("evidence"),
                stock_name=names.get(row["symbol"]) or ((item.get("extra") or {}).get("raw_pool") or {}).get(
                    "name"
                ),
                theme=item.get("theme"),
                streak=item.get("streak"),
                turnover=item.get("turnover"),
                cap=item.get("float_cap"),
            )
        )
    latest = max((r["business_date"] for r in events), default=None)
    if with_performance:
        # 资料页单独批量查询净买标的，市场总览无需扫描日线。
        days = [d for d in source.days if d >= start]
        positions = {d: i for i, d in enumerate(days)}
        groups = defaultdict(list)
        for r in result:
            if r["code"] and r["net"] > 0:
                groups[r["code"]].append(r)
        symbols = {r["symbol"] for rows in groups.values() for r in rows}
        bars = source.bars(symbols, full=True, start=start)
        items = profiles(result + partial, len(days))
        for item in items:
            code = item["code"]
            current = next(
                (a for a in labels[code] if a["since"] <= source.day <= a["until_day"]),
                {},
            )
            item["label"] = current.get("label")
            item["performance"] = performance(groups[code], days, bars, positions)
        return {
            "institutions": institution_stocks(seats, names),
            "profiles": items,
            "seats": result,
            "partial": partial,
            "days": len(days),
            "latest": latest,
            "pool_days": len({day for day, _ in pools}),
        }
    # 原始名次和净额分开。即使无法确认另一侧金额，仍可查看该方向的实际披露。
    selected = requested or latest
    reasons = {
        e["event_id"]: e["reason"] for e in events if e["business_date"] == selected
    }
    stocks = {}
    changes = defaultdict(set)
    for event in events:
        if event["business_date"] != selected:
            continue
        symbol = event["security_id"]
        item = pools.get((selected, symbol), {})
        stocks[symbol] = {
            "symbol": symbol,
            "industry": sectors.get((selected, symbol)),
            "name": names.get(symbol) or ((item.get("extra") or {}).get("raw_pool") or {}).get("name"),
        }
        if (
            not is_interval(event, event["reason"])
            and event.get("change_pct") is not None
        ):
            changes[symbol].add(event["change_pct"])
    if stocks:
        for master in source.read(
            "证券", start=date.min, fields="business_date,provider,security_id,name"
        ):
            symbol = master["security_id"]
            if (
                symbol in stocks
                and master["business_date"] <= selected
                and master["name"]
            ):
                stocks[symbol]["name"] = master["name"]
    for symbol, stock in stocks.items():
        values = changes[symbol]
        stock["change"] = next(iter(values)) if len(values) == 1 else None
    days = len([d for d in source.days if d >= start])
    intervals = {
        e["event_id"]
        for e in events
        if e["business_date"] == selected and is_interval(e, e["reason"])
    }
    rankings = [
        {
            "event": r["event_id"],
            "interval": r["event_id"] in intervals,
            "symbol": r["symbol"],
            "reason": reasons[r["event_id"]],
            "side": r["side"],
            "rank": r["rank"],
            "name": r["dept_name"],
            "code": codes.get(
                (r["event_id"], r["side"], r["rank"], r["symbol"], selected)
            ),
            "buy": r["buy"],
            "sell": r["sell"],
        }
        for r in entries
        if r["business_date"] == selected
        and (r["event_id"], selected, r["symbol"]) in keys
        and r["side"] in ("buy", "sell")
        and r["rank"] is not None
        and 1 <= r["rank"] <= 5
    ]
    return {
        "seats": result,
        "partial": partial,
        "profiles": profiles(result + partial, days),
        "days": days,
        "stocks": list(stocks.values()),
        "latest": latest,
        "rankings": sorted(rankings, key=lambda r: (r["event"], r["side"], r["rank"])),
        "pool_days": len({day for day, _ in pools}),
    }

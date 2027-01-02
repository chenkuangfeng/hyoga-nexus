"""全榜按日观察。公开事件与量化模型的可训练样本分别处理。"""

from collections import defaultdict
from datetime import date, timedelta
from math import prod

from ..review.seats import anonymous_institution, disclosures, is_interval
from ..review.source import Source
from .profiles import profile_labels


def summarize(events):
    """仅累计可核对的单日金额，保留所有上榜原因和冲突提示。"""
    daily = [e for e in events if not is_interval(e, e.get("reason"))]
    totals = {tuple(e.get(k) for k in ("buy", "sell", "net", "amount")) for e in daily}
    conflict = len(totals) > 1
    item = daily[0] if daily and not conflict else {}
    return dict(
        reasons=list(dict.fromkeys(e.get("reason") or "未披露原因" for e in events)),
        window="金额冲突"
        if conflict
        else "区间"
        if not daily
        else "单日+区间"
        if len(daily) < len(events)
        else "单日",
        net=item.get("net"),
        amount=item.get("amount"),
        buy=item.get("buy"),
        sell=item.get("sell"),
        change=item.get("change_pct"),
        turnover=item.get("turnover"),
    )


def market_rows(source, names, watched, following, aliases):
    """按连续开市日追踪重复上榜、席位再现与截止观察日已知的复合涨幅。"""
    days = source.days[-20:]
    events = source.read("龙虎榜", start=days[0])
    grouped = defaultdict(list)
    ids = {}
    for e in events:
        key = e["business_date"], e["security_id"]
        if key[0] in days:
            grouped[key].append(e)
            ids[e["event_id"]] = key
    if not grouped:
        return []
    entries = [
        r
        for r in source.read("席位", start=days[0])
        if ids.get(r["event_id"]) == (r["business_date"], r["symbol"])
    ]
    seats = defaultdict(list)
    for r in disclosures(events, entries):
        seats[r["day"], r["symbol"]].append(r)
    symbols = {s for _, s in grouped}
    bars = {
        (r["day"], r["symbol"]): r["change_pct"]
        for r in source.facts("日线", symbols, days[0], "change_pct,volume", full=True)
        if (r["volume"] or 0) > 0
    }
    industries = defaultdict(set)
    for r in source.board_rows("行业", source.day):
        if r["business_date"] == source.day:
            industries[r["stock_code"]].add(r["subject"])
    history = defaultdict(list)
    seen = defaultdict(set)
    result = []
    for (day, symbol), batch in sorted(grouped.items()):
        i = days.index(day)
        gains = []
        for period in (1, 3, 5, 10):
            moves = [bars.get((d, symbol)) for d in days[i + 1 : i + 1 + period]]
            gains.append(
                prod(1 + x for x in moves) - 1
                if len(moves) == period and None not in moves
                else None
            )
        records = seats[day, symbol]
        codes = {str(r["code"]) for r in records if r["code"]}
        kinds = set()
        for r in records:
            label = next(
                (
                    a["label"]
                    for a in aliases.get(str(r["code"]), [])
                    if r["code"] and a["since"] <= day <= a["until_day"]
                ),
                "",
            )
            r["alias"] = label
            name = r["name"]
            kinds.add(
                "机构专用"
                if anonymous_institution(name) or label.startswith("机构：")
                else "股通专用"
                if "股通专用" in name or name in ("沪股通", "深股通") or label.startswith("陆股通：")
                else "外资" if label.startswith("外资：")
                else "券商自营" if label.startswith("券商自营：")
                else "量化标注"
                if label.startswith("量化：")
                else "游资标注"
                if label.startswith("游资：")
                else "营业部"
                if "营业部" in name
                else "其他"
            )
        history[symbol].append(day)
        result.append(
            dict(
                day=day,
                symbol=symbol,
                name=names.get(symbol),
                industry="、".join(sorted(industries[symbol[3:]]))
                if day == source.day
                else "",
                watch=symbol in watched,
                follow=bool(codes & following),
                hits=len(history[symbol]),
                repeat=sorted(codes & seen[symbol]),
                kinds=sorted(kinds),
                seats=[
                    dict(
                        **{
                            k: seat[k]
                            for k in (
                                "name",
                                "code",
                                "alias",
                                "window",
                                "buy",
                                "sell",
                                "net",
                            )
                        },
                        details=[
                            dict(side=d["side"], rank=d["rank"])
                            for d in seat["details"]
                        ],
                    )
                    for seat in records
                ],
                gains=gains,
                **summarize(batch),
            )
        )
        seen[symbol].update(codes)
    return result


def latest_day(db, markets, end: date):
    """在计划授权范围内找最近六十天的最后一次披露。"""
    return max(
        (
            r["business_date"]
            for m in markets
            for r in Source(db, m, end).read(
                "龙虎榜",
                start=end - timedelta(days=60),
                fields="business_date,provider",
            )
        ),
        default=None,
    )


def snapshot(db, markets, end: date, latest: bool):
    """全部市场共用同一观察日。默认最多向前查找六十个自然日。"""
    day = (latest_day(db, markets, end) or end) if latest else end
    names = {
        r["symbol"]: r["name"]
        for r in db.execute("SELECT symbol,name FROM security_directory")
    }
    watched = {r["symbol"] for r in db.execute("SELECT symbol FROM watchlist_item")}
    following = {r["code"] for r in db.execute("SELECT code FROM dragon_follow")}
    aliases = defaultdict(list)
    for r in profile_labels(db, date.min, day):
        aliases[r["code"]].append(r)
    rows = []
    coverage = {}
    for m in markets:
        source = Source(db, m, day)
        batch = market_rows(source, names, watched, following, aliases)
        rows.extend(batch)
        coverage[m] = dict(
            days=min(20, len(source.days)) if source.open else 0,
            count=sum(r["day"] == day for r in batch),
        )
    picks = []
    for report in db.execute(
        """SELECT DISTINCT ON(market) market,edition,payload->'selected' AS items
        FROM dragon_report WHERE day=%s AND market=ANY(%s) ORDER BY market,edition DESC""",
        (day, list(markets)),
    ):
        for item in report["items"] or []:
            picks.append(
                dict(
                    symbol=item["symbol"],
                    name=names.get(item["symbol"]),
                    score=item.get("score"),
                    edition=report["edition"],
                )
            )
    return dict(day=day, rows=rows, coverage=coverage, picks=picks)

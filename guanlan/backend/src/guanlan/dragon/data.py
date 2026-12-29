"""从计划允许的本地数据构建单日榜研究集。区间和匿名披露只供核对。"""

from collections import Counter, defaultdict
from datetime import date, datetime, time

from ..market.windows import ZONE
from ..research.fundamentals import _day
from ..review.seats import disclosures
from ..review.source import Source

BAR = "opening,closing,high,low,volume,reference_price,previous_close,change_pct,amount,fetched_at"


def visible(rows: list, at: datetime | None) -> list:
    """快照按数据实际写入时间截断。回放使用当前可见修订。"""
    return [
        r for r in rows if at is None or (r.get("updated_at") or r["fetched_at"]) <= at
    ]


def prices(
    source: Source, symbols: set, start: date, at: datetime | None = None
) -> dict:
    """按标的和交易日索引未复权日线。"""
    return {
        (r["symbol"], r["day"]): r
        for r in visible(source.facts("日线", symbols, start, BAR, full=True), at)
    }


def load(source: Source, at: datetime | None = None) -> tuple:
    """合并同日同股上榜原因，拒绝孤立席位、双侧不完整或金额冲突。"""
    events = visible(source.read("龙虎榜"), at)
    entries = visible(source.read("席位"), at)
    ids = {e["event_id"]: (e["business_date"], e["security_id"]) for e in events}
    raw_counts = Counter(r["business_date"] for r in entries)
    entries = [
        r
        for r in entries
        if ids.get(r["event_id"]) == (r["business_date"], r["symbol"])
    ]
    sides = defaultdict(set)
    for r in entries:
        sides[r["event_id"]].add(r["side"])
    seats = disclosures(events, entries)
    grouped = defaultdict(list)
    for r in seats:
        if r["window"] == "单日":
            grouped[r["day"], r["symbol"]].append(r)
    valid = {}
    conflicts = set()
    audit = defaultdict(Counter)
    for r in entries:
        audit[r["business_date"]]["matched"] += 1
    for r in seats:
        if r["window"] == "区间":
            audit[r["day"]]["interval"] += 1
    missing = []
    for e in events:
        key = e["business_date"], e["security_id"]
        audit[key[0]]["events"] += 1
        if sides[e["event_id"]] != {"buy", "sell"}:
            audit[key[0]]["incomplete"] += 1
            if key[0] == source.day:
                missing.append(key[1])
            continue
        rows = grouped.get(key, [])
        if not any(d["event_id"] == e["event_id"] for r in rows for d in r["details"]):
            continue
        if key in conflicts:
            continue
        prior = valid.get(key)
        if any(r["conflict"] for r in rows) or (
            prior and any(prior[f] != e[f] for f in ("amount", "net", "buy", "sell"))
        ):
            conflicts.add(key)
            valid.pop(key, None)
            audit[key[0]]["conflicts"] += 1
            continue
        if not e["amount"] or e["net"] is None:
            continue
        buyers = {
            str(r["code"]): r["name"] for r in rows if r["code"] and (r["net"] or 0) > 0
        }
        # 匿名席位只保留当次披露，不建立跨日身份；相同证券的多个原因共用一笔金额。
        valid[key] = {
            **e,
            "buyers": buyers,
            "rows": rows,
            "sellers": {
                str(r["code"]): r["name"]
                for r in rows
                if r["code"] and (r["net"] or 0) < 0
            },
        }
    symbols = {s for _, s in valid}
    for row in visible(
        source.facts(
            "交易状态",
            symbols,
            source.lower,
            "updated_at,suspended,risk_tag",
            full=True,
        ),
        at,
    ):
        if row["suspended"] or str(row["risk_tag"]).upper() in {
            "1",
            "ST",
            "*ST",
            "TRUE",
        }:
            valid.pop((row["day"], row["symbol"]), None)
    bars = prices(source, symbols, source.lower, at)
    context = defaultdict(dict)
    branches = {}
    for (d, s), event in valid.items():
        for seat in event["rows"]:
            if "机构专用" in seat["name"]:
                for side, field in (("buy", "instBuy"), ("sell", "instSell")):
                    if any(x["side"] == side for x in seat["details"]):
                        if seat[side] is None:
                            audit[d][field + "Missing"] += 1
                        else:
                            audit[d][field] += seat[side]
            if not seat["code"] or seat["net"] is None:
                continue
            branch = branches.setdefault(
                str(seat["code"]),
                {
                    "code": str(seat["code"]),
                    "first": d,
                    "last": d,
                    "name": seat["name"],
                    "n": 0,
                    "buy": 0.0,
                    "sell": 0.0,
                    "both": 0,
                },
            )
            branch["n"] += 1
            branch["buy"] += seat["buy"]
            branch["sell"] += seat["sell"]
            branch["both"] += int(min(seat["buy"], seat["sell"]) > 0)
            branch["first"] = min(branch["first"], d)
            if d >= branch["last"]:
                branch.update(last=d, name=seat["name"])
        audit[d]["usable"] += 1
        audit[d]["bars"] += int(bool(bars.get((s, d), {}).get("volume")))
        audit[d]["sell"] += int(event["net"] < 0)
        audit[d]["institution"] += int(
            any("机构专用" in x["name"] for x in event["rows"])
        )
        audit[d]["known"] += len(event["buyers"]) + len(event["sellers"])
    daily = [
        {
            "day": d,
            "rows": raw_counts[d],
            **{
                k: audit[d][k]
                if audit[d]["usable"] and not audit[d][k + "Missing"]
                else None
                for k in ("instBuy", "instSell")
            },
            "orphan": raw_counts[d] - audit[d]["matched"],
            **{
                k: audit[d][k]
                for k in (
                    "events",
                    "usable",
                    "incomplete",
                    "conflicts",
                    "interval",
                    "bars",
                    "sell",
                    "institution",
                    "known",
                )
            },
        }
        for d in reversed(source.days)
    ]
    pools = defaultdict(Counter)
    themes = defaultdict(dict)
    for r in visible(source.read("六类池"), at):
        day = r["business_date"]
        pools[day][r["pool"]] += 1
        context[day].setdefault("pool", defaultdict(dict))[r["pool"]][
            r["security_id"]
        ] = r
        if r["pool"] == "涨停":
            theme = r["reason"] or r["industry"]
            themes[day][r["security_id"]] = (theme, r["streak"])
            if theme:
                pools[day][("题材", theme)] += 1
    for r in visible(source.read("市场汇总"), at):
        context[r["business_date"]]["summary"] = r
    for name, fields in (
        ("估值", "float_cap,market_cap,pe,pb"),
        ("筹码分布", "profit_ratio,average_cost,concentration,cost_low,cost_high"),
    ):
        for r in visible(
            source.facts(
                name, symbols, source.lower, "updated_at," + fields, full=name == "估值"
            ),
            at,
        ):
            if (r["day"], r["symbol"]) in valid:
                valid[r["day"], r["symbol"]].update(
                    {k: r[k] for k in fields.split(",")}
                )
    for r in visible(source.read("资金分档"), at):
        key = r["business_date"], r["security_id"]
        if key in valid:
            valid[key].setdefault("flows", {})[r["bucket"]] = r["net_ratio"]
    notices = defaultdict(list)
    for r in visible(source.read("事件索引"), at):
        if r["security_id"] in symbols:
            notices[r["security_id"]].append(
                (
                    r["business_date"],
                    str(r["category"] or "") + " " + str(r["title"] or ""),
                )
            )
    for (d, s), event in valid.items():
        # 索引只有日期时次日可用。没有任何公告证据时不将六项事件标成否。
        event["notices"] = [
            title for stamp, title in notices[s] if 0 < (d - stamp).days <= 30
        ]
    finance = defaultdict(list)
    reports = source.read("指标", start=date.min)
    if not reports:
        reports = source.read("指标", start=date.min, universe=True)
    for r in visible(reports, at):
        if r["security_id"] not in symbols:
            continue
        extra = r["extra"] or {}
        stamps = [
            _day(extra[k])
            for k in (
                "filing_date",
                "published_at",
                "notice_date",
                "publish_date",
                "announcement_date",
                "disclosure_date",
                "announce_date",
            )
            if extra.get(k)
        ]
        if not stamps or None in stamps:
            continue
        if extra.get("source_updated_at"):
            revised = _day(extra["source_updated_at"])
            if not revised:
                continue
            stamps.append(revised)
        finance[r["security_id"]].append((max(r["business_date"], *stamps), r))
    # 来源覆盖与真正可用于预测的样本数分开，便于核查截止后补采。
    source.coverage["有效单日榜"] = {"count": len(valid)}
    source.coverage["有披露日期的财务"] = {"count": sum(map(len, finance.values()))}
    return (
        valid,
        bars,
        pools,
        themes,
        finance,
        [{**r,"theme":themes[source.day].get(r["symbol"],(None,None))[0]}
         for r in seats if r["day"] == source.day],
        sorted(set(missing)),
        context,
        daily,
        sorted(branches.values(), key=lambda r: -r["n"]),
    )


def outcome(bars: dict, symbol: str, days: list) -> dict:
    """首日开盘进、次日收盘出。保守排除一价、缺量和除权断点。"""
    if len(days) < 3:
        return {"status": "待结算"}
    a, b, c = [bars.get((symbol, d)) for d in days[:3]]
    if not a or not b or not c or not a["closing"]:
        return {"status": "缺行情"}
    for r, prev in ((b, a), (c, b)):
        if not all(
            (r[k] or 0) > 0 for k in ("opening", "closing", "volume", "high", "low")
        ):
            return {"status": "停牌或缺值"}
        ref = r.get("reference_price") or r.get("previous_close")
        if ref and abs(ref - prev["closing"]) > 0.005:
            return {"status": "价格口径变化"}
        if r["high"] <= r["low"]:
            return {"status": "入场一价" if r is b else "退出受限"}
    return {
        "status": "已结算",
        "gap": round(100 * (b["opening"] / a["closing"] - 1), 3),
        "profit": round(100 * (c["closing"] / b["opening"] - 1) - 0.25, 3),
    }


def auction(source: Source, items: list) -> dict:
    """仅展示开盘集合竞价参考价对应的历史情景，不改写原排名。"""
    rows = source.facts(
        "集合竞价",
        {x["symbol"] for x in items},
        source.day,
        "auction_at,indicative_price",
    )
    result = {}
    for r in sorted(rows, key=lambda x: x["auction_at"]):
        stamp = r["auction_at"].astimezone(ZONE)
        if (
            stamp.date() != source.day
            or not time(9, 25) <= stamp.time() < time(9, 30)
            or not r["indicative_price"]
        ):
            continue
        for item in items:
            if item["symbol"] == r["symbol"]:
                gap = round(100 * (r["indicative_price"] / item["close"] - 1), 2)
                result[r["symbol"]] = {
                    "gap": gap,
                    "time": stamp.isoformat(),
                    "scenario": item["scenarios"][bucket(gap)],
                }
    return result


def bucket(gap: float) -> int:
    """开盘涨幅以百分点表示。"""
    return sum(gap >= v for v in (-3, 0, 3, 5, 7))

"""从计划允许的本地数据构建单日榜研究集。区间和匿名披露只供核对。"""

from collections import Counter, defaultdict
from datetime import date, datetime, time

from ..market.windows import ZONE
from ..research.fundamentals import _day
from ..review.seats import disclosures
from ..review.source import Source

BAR = "opening,closing,high,low,volume,reference_price,previous_close,fetched_at"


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
    missing = []
    for e in events:
        key = e["business_date"], e["security_id"]
        if sides[e["event_id"]] != {"buy", "sell"}:
            if key[0] == source.day:
                missing.append(key[1])
            continue
        rows = grouped.get(key, [])
        if not any(d["event_id"] == e["event_id"] for r in rows for d in r["details"]):
            continue
        if any(r["conflict"] for r in rows) or not e["amount"] or e["net"] is None:
            continue
        buyers = {
            str(r["code"]): r["name"] for r in rows if r["code"] and (r["net"] or 0) > 0
        }
        if buyers:
            valid[key] = {**e, "buyers": buyers}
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
    pools = defaultdict(Counter)
    themes = defaultdict(dict)
    for r in visible(source.read("六类池"), at):
        day = r["business_date"]
        pools[day][r["pool"]] += 1
        if r["pool"] == "涨停":
            theme = r["reason"] or r["industry"]
            themes[day][r["security_id"]] = (theme, r["streak"])
            if theme:
                pools[day][("题材", theme)] += 1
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
        [r for r in seats if r["day"] == source.day],
        sorted(set(missing)),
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

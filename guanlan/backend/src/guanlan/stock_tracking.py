"""按股票及业务数据集跟踪实收边界和已确认的请求边界，不推算中间缺口。"""

import re
from datetime import date

STOCK = re.compile(r"(?:(?:SH|SZ|BJ)\.\d{6}|HK\.\d{5})")


def bounds(db, dataset: str, symbols) -> dict[str, tuple[date, date]]:
    """批读确认过的日期范围。未建档的股票交给首次采集。"""
    return {
        r["symbol"]: (r["checked_from"], r["checked_until"])
        for r in db.execute(
            """SELECT symbol, checked_from, checked_until FROM stock_collection_cursor
            WHERE dataset=%s AND symbol=ANY(%s) AND checked_from IS NOT NULL
            AND checked_until IS NOT NULL""",
            (dataset, list(symbols)),
        )
    }


def record(db, dataset: str, provider: str, observations, *, checked=None):
    """按证券批量合并有效记录；空响应仅在外层明确核实后传入 checked。与事实同事务提交。"""
    spans = {}
    for symbol, day in observations:
        if not symbol or not STOCK.fullmatch(symbol):
            continue
        if isinstance(day, str):
            day = date.fromisoformat(day)
        lo, hi = spans.get(symbol, (day, day))
        spans[symbol] = min(lo, day), max(hi, day)
    checked = checked or {}
    keys = sorted(spans.keys() | {s for s in checked if s and STOCK.fullmatch(s)})
    if not keys:
        return
    actual = [spans.get(s, (None, None)) for s in keys]
    verified = [checked.get(s, pair) for s, pair in zip(keys, actual, strict=True)]
    db.execute(
        """INSERT INTO stock_collection_cursor AS c
        (symbol,dataset,provider,earliest_date,latest_date,checked_from,checked_until)
        SELECT s,%s,%s,a,b,x,y FROM unnest(%s::text[],%s::date[],%s::date[],%s::date[],%s::date[]) t(s,a,b,x,y)
        ORDER BY s ON CONFLICT(symbol,dataset) DO UPDATE SET
        earliest_date=least(c.earliest_date,excluded.earliest_date),
        latest_date=greatest(c.latest_date,excluded.latest_date),
        checked_from=least(c.checked_from,excluded.checked_from),
        checked_until=greatest(c.checked_until,excluded.checked_until),
        provider=excluded.provider,last_success_at=clock_timestamp()""",
        (
            dataset,
            provider,
            keys,
            *([p[i] for p in pairs] for pairs in (actual, verified) for i in (0, 1)),
        ),
    )


def trim(mask: int, first: date, span) -> int:
    """从交易日集合中扣除已检查区间，只留下前后两段。"""
    if not mask or not span:
        return mask
    lo, hi = span
    start = max(0, (lo - first).days)
    stop = min(mask.bit_length(), (hi - first).days + 1)
    if start >= stop:
        return mask
    return mask & ~((1 << stop) - (1 << start))


def windows(
    db, dataset, symbol, start, end, *, single=False, incremental=False, calendar=None
):
    """按已检查日期扩展前后边界，开市日内的空洞只交给定向修复。"""
    from .collection.modes import windows as expand
    from .collection.status import suspensions

    span = bounds(db, dataset, [symbol]).get(symbol, (None, None))
    result = []
    for lo, hi in expand(
        "incremental" if incremental else "history", start, end, *span
    ):
        if calendar is None:
            days = {
                r["business_date"]: r["is_open"]
                for r in db.execute(
                    """SELECT business_date,is_open FROM trade_calendar
                WHERE market=%s AND business_date BETWEEN %s AND %s""",
                    (symbol[:2], lo, hi),
                )
            }
        else:
            days = {d: v for d, v in calendar.items() if lo <= d <= hi}
        if single and not any(v is not None for v in days.values()):
            result.append((lo, hi))
            continue
        opened = {d for d, v in days.items() if v}
        if not opened:
            continue
        if dataset != "交易状态":
            halted = {d for _, d in suspensions(db, [symbol], lo, hi)}
            if opened <= halted:
                record(
                    db,
                    dataset,
                    "security_status",
                    (),
                    checked={symbol: (min(opened), max(opened))},
                )
                continue
            opened -= halted
        # 仅跨越日历明确休市的日期，避免请求跨越未知日历或已排除的停牌。
        first = previous = None
        for day in sorted(days):
            if (
                previous is None
                or (day - previous).days != 1
                or days[day] is None
                or (days[day] and day not in opened)
            ):
                first = None
            previous = day
            if day not in opened:
                continue
            if first is None or (dataset != "日线" and (day - first).days >= 600):
                first = day
                result.append((day, day))
            else:
                result[-1] = (first, day)
    return result

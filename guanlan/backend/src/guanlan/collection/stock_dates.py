"""复用个股截止日和历史截面。按授权股票及交易日筛选，按市场分批提交。"""

from collections import Counter, defaultdict
from datetime import timedelta

from ..market.pacing import cooldown
from . import daily_history, licensed, tushare


def collect(cfg, task, progress, call, symbols, first, end, guard, fetcher, store):
    """只向来源请求密集缺口。保留未返回、未通过校验及限频后的股票供逐股补采。"""
    ds = task["dataset"]
    tracker = task["dataset_tracker"]
    symbols = [s for s in symbols if s[:2] in ("SH", "SZ", "BJ")]
    if len(symbols) < 2:
        return {}
    calendars = defaultdict(int)
    with cfg.db() as db:
        guard(db, task, progress)
        try:
            token = licensed.credential(db, cfg, tushare.PROVIDER)
        except ValueError:
            return {}
        listings = {
            r["symbol"]: (r["list_date"], r["delist_date"])
            for r in db.execute(
                """SELECT DISTINCT ON (symbol) symbol,list_date,delist_date FROM security_master
                WHERE symbol=ANY(%s) AND business_date<=%s ORDER BY symbol,business_date DESC,updated_at DESC,id DESC""",
                (symbols, end),
            )
        }
        for row in db.execute(
            "SELECT market,business_date FROM trade_calendar WHERE is_open AND business_date BETWEEN %s AND %s",
            (first, end),
        ):
            calendars[row["market"]] |= 1 << (row["business_date"] - first).days
    needs = {}
    for i in range(0, len(symbols), daily_history.BLOCK):
        with cfg.db() as db:
            guard(db, task, progress)
            needs.update(
                daily_history.masks(
                    db,
                    symbols[i : i + daily_history.BLOCK],
                    first,
                    end,
                    listings,
                    calendars,
                    boundary_only=True,
                    dataset=ds,
                )
            )
    for symbol in needs.keys() & task.get("close_skips", {}).keys():
        needs[symbol] &= ~(1 << (end - first).days)
    union = 0
    for mask in needs.values():
        union |= mask
    minimum = 2 if union.bit_count() == 1 else daily_history.MINIMUM
    seen, written = Counter(), Counter()
    pending = defaultdict(list)

    def flush():
        """同一批次的实际记录、水位和写入计数在同一事务提交。"""
        for market, records in pending.items():
            for i in range(0, len(records), 2000):
                chunk = records[i : i + 2000]
                counts = {}
                with cfg.db() as db:
                    guard(db, task, progress)
                    store(db, task, ds, market, tushare.PROVIDER, chunk, changes=counts)

                    def check(conn, chunk=chunk, counts=counts):
                        tracker.log(
                            "批量更新成功",
                            tushare.PROVIDER,
                            received=len(chunk),
                            written=sum(counts.values()),
                        )
                        tracker.next_update = 0
                        guard(conn, task, progress)

                    db.guard_publication(check)
                written.update(counts)
        pending.clear()

    while union:
        bit = union & -union
        union ^= bit
        day = first + timedelta(days=bit.bit_length() - 1)
        wanted = [s for s, m in needs.items() if m & bit]
        if len(wanted) < minimum:
            continue
        tracker.row.update(status_day=str(day), batch_size=len(wanted))
        try:
            snapshot = tushare.snapshot(call, token, ds, day)
        except daily_history.REMOTE_ERRORS as exc:
            if str(exc) == "identity":
                raise
            if isinstance(exc, tushare.Limited):
                with cfg.db() as db:
                    cooldown(db, tushare.pace_key(tushare.PROVIDER, ds), exc.seconds)
            break
        for symbol in wanted:
            raw = snapshot.get(symbol)
            if not raw:
                continue
            market = symbol[:2]
            q = fetcher.transform_query(
                tushare.PROVIDER, ds, market, [symbol], day, day
            )
            try:
                facts = [
                    fetcher.transform_data(q, r)
                    for r in (raw if ds == "资金分档" else [raw])
                ]
            except (ValueError, ArithmeticError, TypeError, KeyError):
                continue
            if len({f.key for f in facts if f}) != (5 if ds == "资金分档" else 1):
                continue
            pending[market].extend(
                {"s": symbol, "d": f.business, "b": f.body, "k": f.key} for f in facts
            )
            needs[symbol] &= ~bit
            seen[symbol] += len(facts)
        if sum(map(len, pending.values())) >= 20000:
            flush()
    flush()
    tracker.row.pop("status_day", None)
    tracker.row.pop("batch_size", None)
    return {
        s: (mask, seen[s], written[s], calendars[s[:2]]) for s, mask in needs.items()
    }

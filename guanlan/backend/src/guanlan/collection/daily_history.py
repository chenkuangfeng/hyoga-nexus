"""全市场日线预检。按股票保存开市日缺口位图，按日期复用授权截面。"""

from collections import Counter, defaultdict
from datetime import date, timedelta

import httpx

from ..market.pacing import SourceError, cooldown
from ..market.providers.bse import history_start
from . import reliability, tushare
from .status import suspensions

MINIMUM = 100
BLOCK = 200
WINDOW = 32
REMOTE_ERRORS = (
    ValueError,
    ArithmeticError,
    TypeError,
    KeyError,
    IndexError,
    httpx.HTTPError,
    SourceError,
)


def bounds(call, token, symbols, listings):
    """仅为已选但缺少上市信息的代码查询上市、退市边界。不能由缺行推断退市。"""
    unknown = {s for s in symbols if not listings.get(s, (None,))[0]}
    for status in ("L", "D"):
        if not unknown:
            break
        pending = {}
        for row in tushare._query(
            call, token, "证券", {"list_status": status}, lifetime=True
        ):
            code = row["ts_code"]
            symbol = code[-2:] + "." + code[:6]
            if symbol not in unknown:
                continue
            if (
                code != symbol[3:] + "." + symbol[:2]
                or row["symbol"] != symbol[3:]
                or row["list_status"] != status
                or symbol in pending
            ):
                raise ValueError("identity")
            lo = date.fromisoformat(row["list_date"])
            hi = date.fromisoformat(row["delist_date"]) if status == "D" else None
            if hi and hi <= lo:
                raise ValueError("invalid_period")
            pending[symbol] = (lo, hi)
        listings.update(pending)
        unknown.difference_update(pending)


def masks(db, members, first, end, listings, calendars):
    """只使用已确认交易日。整段没有可用日历的市场留给原逐股分支。"""
    needs = {}
    for symbol in members:
        market = symbol[:2]
        if market not in calendars:
            continue
        listed, retired = listings.get(symbol, (None, None))
        lo = history_start(symbol, max(first, listed or first))
        hi = min(end, retired - timedelta(days=1)) if retired else end
        needs[symbol] = (
            (
                calendars[market]
                & (-1 << (lo - first).days)
                & ((1 << ((hi - first).days + 1)) - 1)
            )
            if lo <= hi
            else 0
        )
    if not needs:
        return {}
    for row in db.facts(
        "daily_bar",
        """SELECT symbol,array_agg(day) AS days FROM daily_bar
           WHERE symbol=ANY(?) AND adjust='none' AND day BETWEEN ? AND ? GROUP BY symbol""",
        (list(needs), first, end),
        symbols=set(needs),
        lo=first,
        hi=end,
    ):
        for day in row["days"]:
            needs[row["symbol"]] &= ~(1 << (day - first).days)
    for symbol, day in suspensions(db, list(needs), first, end):
        needs[symbol] &= ~(1 << (day - first).days)
    return needs


def ranges(mask, first, opened):
    """把仍缺失的开市日按连续区间交给逐股适配器，不跨已实收日期。"""
    result = []
    while mask:
        bit = mask & -mask
        day = first + timedelta(days=bit.bit_length() - 1)
        if result and not (opened & (bit - 1)):
            result[-1] = (result[-1][0], day)
        else:
            result.append((day, day))
        opened &= ~((bit << 1) - 1)
        mask ^= bit
    return result


def prepare(
    cfg, task, progress, call, token, members, first, end, guard, normalize, store_daily
):
    """大范围历史按日请求，分多日和小批证券提交，未提交单元重启后按实收重查。"""
    tracker = task["dataset_tracker"]
    row = tracker.row
    with cfg.db() as db:
        guard(db, task, progress)
        listings = {
            r["symbol"]: (r["list_date"], r["delist_date"])
            for r in db.execute(
                """SELECT DISTINCT ON (symbol) symbol,list_date,delist_date FROM security_master
            WHERE symbol=ANY(%s) AND business_date<=%s ORDER BY symbol,business_date DESC,updated_at DESC,id DESC""",
                (members, end),
            )
        }
        listings.update(task.get("listing_bounds", {}))
        calendars = defaultdict(int)
        for r in db.execute(
            """SELECT market,business_date FROM trade_calendar
                   WHERE business_date BETWEEN %s AND %s AND is_open""",
            (first, end),
        ):
            calendars[r["market"]] |= 1 << (r["business_date"] - first).days
    for market, calendar in task.get("status_calendars", {}).items():
        for day, opened in calendar.items():
            if opened and first <= day <= end:
                calendars[market] |= 1 << (day - first).days
    if token:
        task.update(dataset="证券", vendor=tushare.PROVIDER)
        try:
            bounds(call, token, members, listings)
        except REMOTE_ERRORS as exc:
            if isinstance(exc, tushare.Limited):
                with cfg.db() as db:
                    cooldown(
                        db, tushare.pace_key(tushare.PROVIDER, "证券"), exc.seconds
                    )
        finally:
            task["dataset"] = "日线"
            task.pop("vendor", None)
    needs = {}
    for i in range(0, len(members), BLOCK):
        row["checking"] = i
        with cfg.db() as db:
            guard(db, task, progress)
            needs.update(
                masks(db, members[i : i + BLOCK], first, end, listings, calendars)
            )
    for symbol in task.get("close_skips", {}):
        if symbol in needs:
            needs[symbol] &= ~(1 << (end - first).days)
    row.pop("checking", None)
    changes, received = Counter(), Counter()
    attempted = 0
    if token:
        task["vendor"] = tushare.PROVIDER
        try:
            attempted = collect(
                cfg,
                task,
                progress,
                call,
                token,
                needs,
                first,
                end,
                guard,
                normalize,
                store_daily,
                changes,
                received,
            )
        finally:
            task.pop("vendor", None)
    return needs, calendars, changes, received, attempted


def collect(
    cfg,
    task,
    progress,
    call,
    token,
    needs,
    first,
    end,
    guard,
    normalize,
    store_daily,
    changes,
    received,
):
    """只请求缺口密集的日期。限流后提交已接收的批次并转逐股补缺。"""
    tracker = task["dataset_tracker"]
    days = []
    for i in range((end - first).days, -1, -1):
        bit = 1 << i
        if sum(bool(mask & bit) for mask in needs.values()) >= MINIMUM:
            days.append((first + timedelta(days=i), bit))
    attempted = 0
    tracker.row.update(days_total=len(days), days_done=0)
    for offset in range(0, len(days), WINDOW):
        if not reliability.has_space(cfg):
            reliability.stop_for_space(cfg, task)
            return attempted
        batches = defaultdict(list)
        stop = False
        for day, bit in days[offset : offset + WINDOW]:
            tracker.row.update(
                status_day=str(day),
                batch_size=sum(bool(m & bit) for m in needs.values()),
            )
            try:
                snapshot = tushare.snapshot(call, token, "日线", day)
            except REMOTE_ERRORS as exc:
                if isinstance(exc, tushare.Limited):
                    with cfg.db() as db:
                        cooldown(db, tushare.PROVIDER, exc.seconds)
                if str(exc) == "identity":
                    raise
                stop = True
                break
            attempted |= bit
            for symbol, raw in snapshot.items():
                if not raw or not needs.get(symbol, 0) & bit:
                    continue
                try:
                    key, business, sid, body = normalize("日线", symbol[:2], raw)
                except (ValueError, ArithmeticError, TypeError, KeyError):
                    continue
                if sid != symbol or business != str(day):
                    raise ValueError("identity")
                batches[symbol].append({"k": key, "d": business, "s": sid, "b": body})
                needs[symbol] ^= bit
                received[symbol] += 1
        # 同一股票的数十日合并一次，避免按日重写整年份区。
        groups = defaultdict(list)
        for symbol in sorted(batches):
            groups[symbol[:2]].append(symbol)
        for market, group in (
            (market, symbols[i : i + 40])
            for market, symbols in groups.items()
            for i in range(0, len(symbols), 40)
        ):
            with cfg.db() as db:
                guard(db, task, progress)
                store_daily(
                    db,
                    task,
                    market,
                    tushare.PROVIDER,
                    [r for s in group for r in batches[s]],
                    changes=changes,
                )
                guard(db, task, progress)
        tracker.row["days_done"] = attempted.bit_count()
        if stop:
            break
    for key in ("status_day", "batch_size"):
        tracker.row.pop(key, None)
    return attempted

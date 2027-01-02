"""全市场日线预检。按股票保存开市日缺口位图，按股票组请求历史区间或复用单日截面。"""

from collections import Counter, defaultdict
from datetime import date, timedelta
from itertools import groupby

import httpx

from .. import day_coverage, stock_tracking
from ..market.pacing import SourceError, cooldown
from ..market.providers.bse import history_start
from . import daily_stage, reliability, tushare
from .status import suspensions

MINIMUM = 100
BLOCK = 200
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


def masks(
    db, members, first, end, listings, calendars, *, boundary_only=False, dataset="日线"
):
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
    if not boundary_only:
        day_coverage.subtract(db, needs, first, end)
        return needs
    cursors = stock_tracking.bounds(db, dataset, needs)
    for symbol, mask in needs.items():
        needs[symbol] = stock_tracking.trim(mask, first, cursors.get(symbol))
    pending = [s for s, m in needs.items() if m]
    before = {s: needs[s] for s in pending}
    if pending:
        low = min((m & -m).bit_length() - 1 for m in before.values())
        high = max(m.bit_length() - 1 for m in before.values())
        for symbol, day in suspensions(
            db, pending, first + timedelta(days=low), first + timedelta(days=high)
        ):
            needs[symbol] &= ~(1 << (day - first).days)
        stock_tracking.record(
            db,
            dataset,
            "security_status",
            (),
            checked={
                s: (
                    first + timedelta(days=(m & -m).bit_length() - 1),
                    first + timedelta(days=m.bit_length() - 1),
                )
                for s, m in before.items()
                if not needs[s]
            },
        )
    return needs


def verify_fill(db, symbol: str, mask: int, first: date, end: date, item: dict) -> None:
    """备用源可能只返回部分交易日，结算前按本次计划缺口复核已提交清单。"""
    remaining = {symbol: mask}
    day_coverage.subtract(db, remaining, first, end)
    if remaining[symbol]:
        item["error"] = "incomplete"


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
    """大范围历史按股票组请求并提交，未提交单元重启后按实收重查。"""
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
    row.update(daily_covered=row["skipped"], daily_filled=0)
    for i in range(0, len(members), BLOCK):
        row["checking"] = i
        with cfg.db() as db:
            guard(db, task, progress)
            block = masks(
                db,
                members[i : i + BLOCK],
                first,
                end,
                listings,
                calendars,
                boundary_only=True,
            )
        for symbol in block.keys() & task.get("close_skips", {}).keys():
            block[symbol] &= ~(1 << (end - first).days)
        needs.update(block)
        row["daily_covered"] += sum(not m for m in block.values())
    row.pop("checking", None)
    tracker.next_update = 0
    with cfg.db() as db:
        guard(db, task, progress)
    changes, received = Counter(), Counter()
    attempted = {}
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
    # 正常逐股结算仍负责日志与断点，已展示的批量成果不能再计一次。
    tracker.daily_pending = {s for s in members if needs.get(s, 1)}
    return needs, calendars, changes, received, attempted


def stock_groups(needs, first, batch_size):
    """按最长区间的工作日数保守估算，给 daily 单次 6000 行上限留余量。"""
    active = sorted(
        s
        for s, mask in needs.items()
        if mask.bit_count() > 1 and s[:2] in ("SH", "SZ", "BJ")
    )
    for _, members in groupby(active, key=lambda s: s[:2]):
        symbols = list(members)
        union = 0
        for symbol in symbols:
            union |= needs[symbol]
        start = first + timedelta(days=(union & -union).bit_length() - 1)
        end = first + timedelta(days=union.bit_length() - 1)
        weeks, extra = divmod((end - start).days + 1, 7)
        capacity = min(batch_size, 5500 // (weeks * 5 + min(5, extra)))
        if not capacity:
            continue
        for offset in range(0, len(symbols), capacity):
            group = symbols[offset : offset + capacity]
            if group:
                yield group, start, end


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
    """先请求密集日期截面，再请求稀疏多日区间，返回逐股尝试位图。"""
    tracker = task["dataset_tracker"]
    attempted = {}
    try:
        # 先合并跨市场的同日缺口。已请求过的日期有缺行时交给逐股备用源。
        remaining = {
            s: m for s, m in needs.items() if m and s[:2] in ("SH", "SZ", "BJ")
        }
        tried, stopped = _snapshots(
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
            remaining,
        )
        attempted.update({s: m & tried for s, m in remaining.items() if m & tried})
        if stopped:
            return attempted
        sparse = {s: needs[s] for s in remaining if not needs[s] & tried}
        for key in ("status_day", "days_total", "days_done"):
            tracker.row.pop(key, None)
        for symbols, start, last in stock_groups(
            sparse, first, cfg.tushare_daily_batch_size
        ):
            if not reliability.has_space(cfg):
                reliability.stop_for_space(cfg, task)
                return attempted
            tracker.row.update(batch_size=len(symbols), status_day=str(last))
            try:
                result = tushare.daily_range(call, token, symbols, start, last)
            except REMOTE_ERRORS as exc:
                if str(exc) == "identity":
                    raise
                if isinstance(exc, tushare.Limited):
                    with cfg.db() as db:
                        cooldown(db, tushare.PROVIDER, exc.seconds)
                    return attempted
                if str(exc) == "rate_limited":
                    return attempted
                # 多股区间不可用，剩余稀疏缺口走逐股适配器。
                break
            with daily_stage.AnnualStage(
                cfg.warehouse_dir, symbols, single=True
            ) as stage:
                for day, snapshot in result.items():
                    bit = 1 << (day - first).days
                    stage.append(_accepted(snapshot, day, bit, needs, normalize), bit)
                # 部分授权对多代码区间返回成功空表。保留本组缺口，停止后续区间请求。
                if len(symbols) > 1 and not stage.accepted:
                    break
                daily_stage.publish(
                    cfg,
                    task,
                    progress,
                    stage,
                    changes,
                    guard,
                    store_daily,
                    tushare.PROVIDER,
                    needs,
                    received,
                )
            for symbol in symbols:
                attempted[symbol] = needs[symbol]

        return attempted
    finally:
        for key in (
            "status_day",
            "batch_size",
            "batch_done",
            "batch_written",
            "days_total",
            "days_done",
        ):
            tracker.row.pop(key, None)
        tracker.next_update = 0


def _snapshots(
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
    remaining,
):
    """按日期获取密集缺口，返回已请求日期和是否中途停止。"""
    tracker = task["dataset_tracker"]
    if len(remaining) < MINIMUM:
        return 0, False
    union = 0
    for mask in remaining.values():
        union |= mask
    days = []
    while union:
        i = union.bit_length() - 1
        union ^= 1 << i
        bit = 1 << i
        if sum(bool(mask & bit) for mask in remaining.values()) >= MINIMUM:
            days.append((first + timedelta(days=i), bit))
    attempted = 0
    tracker.row.update(days_total=len(days), days_done=0)
    for _, partition in groupby(days, key=lambda pair: pair[0].year):
        window = list(partition)
        stop = False
        with daily_stage.AnnualStage(
            cfg.warehouse_dir, remaining, single=len(window) == 1
        ) as stage:
            for day, bit in window:
                if not reliability.has_space(cfg):
                    reliability.stop_for_space(cfg, task)
                    return attempted, True
                tracker.row.update(
                    status_day=str(day),
                    batch_size=sum(bool(m & bit) for m in remaining.values()),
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
                stage.append(_accepted(snapshot, day, bit, remaining, normalize), bit)
                tracker.row["days_done"] = attempted.bit_count()
            daily_stage.publish(
                cfg,
                task,
                progress,
                stage,
                changes,
                guard,
                store_daily,
                tushare.PROVIDER,
                needs,
                received,
            )
        if stop:
            return attempted, True
    return attempted, False


def _accepted(snapshot, day, bit, needs, normalize):
    """只暂存目标缺口的有效记录，提交成功后再消除缺口。"""
    for symbol, raw in snapshot.items():
        if not raw or not needs.get(symbol, 0) & bit:
            continue
        try:
            key, business, sid, body = normalize("日线", symbol[:2], raw)
        except (ValueError, ArithmeticError, TypeError, KeyError):
            continue
        if sid != symbol or business != str(day):
            raise ValueError("identity")
        yield {"k": key, "d": business, "s": sid, "b": body}

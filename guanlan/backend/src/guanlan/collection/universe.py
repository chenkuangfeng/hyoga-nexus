"""沪深京共享行情。冻结范围只来自本地名录，日常调度只请求已确认的交易日。"""

from datetime import date, timedelta

from ..market.providers.bse import history_start
from ..market.windows import start_date
from .catalog import BOARD_KINDS, THS_KINDS, available_markets
from .status import suspensions


def quote_targets(db, exchanges, now, scheduled):
    """按名录冻结最新报价范围，午休、休市和日历未知时不自动出站。"""
    minute = now.hour * 60 + now.minute
    if scheduled and not (570 <= minute <= 690 or 780 <= minute <= 905):
        return []
    return [
        r["symbol"]
        for r in db.execute(
            """SELECT a.symbol FROM a_share a WHERE a.market=ANY(%s)
        AND (%s OR EXISTS (SELECT FROM trade_calendar c WHERE c.market=a.market
          AND c.business_date=%s AND c.is_open)) ORDER BY a.symbol""",
            (exchanges, not scheduled, now.date()),
        )
    ]


def targets(db, selection, end, initialize, *, scheduled=False):
    """按来源能力和市场冻结执行对象，定时保留当日停牌股以补历史，仍要求市场开市。"""
    rows = db.execute(
        """SELECT a.symbol,a.market FROM a_share a
           WHERE market=ANY(%s) AND (%s OR (
             EXISTS (SELECT FROM trade_calendar c WHERE c.market=a.market
                     AND c.business_date=%s AND c.is_open)
           ))
           ORDER BY a.symbol""",
        (
            selection["exchanges"],
            initialize,
            end,
        ),
    ).fetchall()
    halted = (
        set()
        if initialize or scheduled or "交易状态" in selection["datasets"]
        else suspensions(db, [r["symbol"] for r in rows], end, end)
    )
    symbols = [
        r["symbol"]
        for r in rows
        if (r["symbol"], end) not in halted
        and any(
            r["market"] in available_markets(selection["source"], ds)
            for ds in selection["datasets"]
        )
    ]
    return symbols


def status(db, exchanges, end):
    """逐市场报告最近已确认交易日的实收率，未知日历与空名录不显示为完整。"""
    rows = db.execute(
        """WITH days AS (
          SELECT m AS market,max(business_date) FILTER(WHERE is_open) AS day,
                 bool_or(business_date=%s AND is_open IS NOT NULL) AS known
          FROM unnest(%s::text[]) m LEFT JOIN trade_calendar c ON c.market=m AND business_date<=%s
          GROUP BY m)
        SELECT d.market,d.day,d.known,count(a.symbol) AS total,
          array_agg(a.symbol) FILTER (WHERE a.symbol IS NOT NULL) AS eligible
        FROM days d LEFT JOIN a_share a ON a.market=d.market AND (a.list_date IS NULL OR a.list_date<=d.day)
        GROUP BY d.market,d.day,d.known ORDER BY d.market""",
        (end, exchanges, end),
    ).fetchall()
    for r in rows:
        symbols = r.pop("eligible") or []
        halted = suspensions(db, symbols, r["day"], r["day"])
        symbols = [sym for sym in symbols if (sym, r["day"]) not in halted]
        r["expected"] = len(symbols)
        r["received"] = (
            db.facts(
                "daily_bar",
                "SELECT count(*) AS n FROM daily_bar WHERE day=? AND symbol=ANY(?) AND adjust='none'",
                (r["day"], symbols),
                symbols=symbols,
                lo=r["day"],
                hi=r["day"],
            )[0]["n"]
            if symbols and r["day"]
            else 0
        )
    return rows


def missing(
    db, symbol: str, end: date, years: int, initialize: bool,
    verified_calendar: dict[date, bool] | None = None,
):
    """按实际日线和日历算缺口。无日历的历史允许首次回填，已覆盖区间按已知开市日补洞。"""
    start = start_date(end, years) if initialize else end
    days = {
        r["day"]
        for r in db.facts(
            "daily_bar",
            "SELECT day FROM daily_bar WHERE symbol=? AND adjust='none' AND day BETWEEN ? AND ?",
            (symbol, start, end),
            symbols={symbol},
            lo=start,
            hi=end,
        )
    }
    suspended = suspensions(db, [symbol], start, end)
    if not initialize:
        return [] if days or suspended else [(end, end)]
    listing = db.execute(
        "SELECT list_date FROM a_share WHERE symbol=%s", (symbol,)
    ).fetchone()
    start = history_start(symbol, max(start, (listing or {}).get("list_date") or start))
    bounds = {"lo": min(days, default=None), "hi": max(days, default=None)}
    calendar = verified_calendar
    if calendar is None:
        calendar = {
            r["day"]: r["is_open"]
            for r in db.execute(
                """SELECT c.business_date AS day,c.is_open FROM trade_calendar c
                   WHERE c.market=%s AND c.business_date BETWEEN %s AND %s""",
                (symbol[:2], start, end),
            )
        }
    ranges = []
    # 休市日可跨过，已有交易日和停牌必须切断缺口。页长留给各来源处理。
    contiguous = False
    for i in range((end - start).days + 1):
        day = start + timedelta(days=i)
        opened = calendar.get(day)
        if day in days or (symbol, day) in suspended:
            contiguous = False
            continue
        if opened is False:
            continue
        if opened is None:
            if bounds["lo"] and bounds["lo"] <= day <= bounds["hi"]:
                contiguous = False
                continue
            if day.weekday() >= 5:
                continue
        if contiguous:
            ranges[-1] = (ranges[-1][0], day)
        else:
            ranges.append((day, day))
        contiguous = True
    return ranges


def daily_holes(db, symbol, windows, batch):
    """查找来源响应中的已知开市缺口，剔除本地实收、停牌、上市前和授权窗口外的日期。"""
    first, last = min(lo for lo, _ in windows), max(hi for _, hi in windows)
    received = {date.fromisoformat(r["d"]) for r in batch}
    calendar = {
        r["day"]: r["is_open"] for r in db.execute(
            """SELECT business_date AS day,is_open FROM trade_calendar
               WHERE market=%s AND business_date BETWEEN %s AND %s""",
            (symbol[:2], first, last),
        )
    }
    if not any(opened and d not in received for d, opened in calendar.items()):
        return []
    existing = {r["day"] for r in db.facts(
        "daily_bar", "SELECT day FROM daily_bar WHERE symbol=? AND adjust='none' AND day BETWEEN ? AND ?",
        (symbol, first, last), symbols={symbol}, lo=first, hi=last,
    )}
    halted = suspensions(db, [symbol], first, last)
    listing = db.execute(
        """SELECT list_date FROM security_master WHERE symbol=%s AND business_date<=%s
           AND list_date IS NOT NULL ORDER BY business_date DESC LIMIT 1""", (symbol, last),
    ).fetchone()
    lower = (listing or {}).get("list_date") or first
    gaps = []
    # 连续缺口允许跨已确认的休市日，避免一整段缺失被拆成每周一次请求。
    for lo, hi in sorted(windows):
        contiguous = False
        for i in range((hi - lo).days + 1):
            day = lo + timedelta(days=i)
            if (day < lower or day in existing or day in received
                    or (symbol, day) in halted or calendar.get(day) is None):
                contiguous = False
            elif calendar[day]:
                if contiguous:
                    gaps[-1] = (gaps[-1][0], day)
                else:
                    gaps.append((day, day))
                contiguous = True
    return gaps


def daily_pages(ranges, source):
    """东财上限一万行，BaoStock 与 Tushare 内部分页。其他来源沿用每页 600 自然日。"""
    for start, end in ranges:
        if source in ("eastmoney", "baostock", "tushare_pro"):
            yield start, end
            continue
        while start <= end:
            stop = min(start + timedelta(days=599), end)
            yield start, stop
            start = stop + timedelta(days=1)


MEMBERS = {"行业成员": "industry", "概念成员": "concept"}
EXTRAS = {"日线", "行情快照", "估值", "股本", "指标", "资金分档"}


def full_boards(selection):
    """返回显式使用完整目录的数据集，兼容旧的成员共用开关。"""
    selected = set(selection.get("all_boards", []))
    if selection.get("all_members"):
        selected.update(MEMBERS)
    return selected.intersection(selection["datasets"])


def directory(db, selection, end):
    """冻结最新东财目录，兼容未标注分类体系的本地导入。"""
    result = {}
    for dataset, scope in THS_KINDS.items():
        if dataset not in selection["datasets"]:
            continue
        rows = db.execute(
            """SELECT name FROM public_ths_directory
               WHERE provider='ths' AND board_type=%s AND business_date=(
                 SELECT max(business_date) FROM public_ths_directory
                 WHERE provider='ths' AND business_date<=%s)
               GROUP BY name HAVING count(DISTINCT board_code)=1 ORDER BY name""",
            (scope.removeprefix("ths_"), end),
        )
        result[dataset] = [r["name"] for r in rows]
    for dataset, kind in BOARD_KINDS.items():
        if dataset not in selection["datasets"]:
            continue
        rows = db.execute(
            """WITH directory AS (
                   SELECT name,business_date FROM board_catalog
                   WHERE group_type=%s AND business_date<=%s
                     AND (taxonomy='eastmoney' OR (taxonomy IS NULL AND provider IN ('eastmoney','csv')))
               )
               SELECT DISTINCT name FROM directory
               WHERE business_date=(SELECT max(business_date) FROM directory)
               AND nullif(trim(name),'') IS NOT NULL ORDER BY name""",
            (kind, end),
        )
        names = [r["name"] for r in rows]
        if not names:
            return {}
        result[dataset] = names
    return result


def register_shared(db, selection, symbols):
    """只保护所选来源支持的证券及数据集，未选择的自选专属数据仍可清理。"""
    db.execute(
        "INSERT INTO shared_security SELECT unnest(%s::text[]) ON CONFLICT DO NOTHING",
        (symbols,),
    )
    for ds in EXTRAS.intersection(selection["datasets"]):
        markets = available_markets(selection["source"], ds)
        db.execute(
            """INSERT INTO shared_dataset SELECT s,%s FROM unnest(%s::text[]) s
            WHERE split_part(s,'.',1)=ANY(%s) ON CONFLICT DO NOTHING""",
            (ds, symbols, markets),
        )


def scheduled_gaps(
    db, dataset: str, symbol: str, start: date, end: date, *, single=False, force=False, incremental=False, revision=0, calendar=None
):
    """按上市日、日历、实收和停牌切分区间。单股无日历可扩展边界，强制时忽略实收。"""
    from .tables import table_name

    table = table_name(dataset)
    column = "day" if dataset == "日线" else "business_date"
    condition = ""
    if dataset == "日线":
        # 与入库校验一致，错误币种或显式成交量换算冲突不能算已覆盖。
        currency = "HKD" if symbol.startswith("HK.") else "CNY"
        condition = f""" AND adjust='none' AND currency='{currency}'
            AND (raw_volume IS NULL OR volume IS NULL OR volume_unit IS NULL
                 OR volume_unit NOT IN ('share','lot_100')
                 OR try_cast(volume AS DECIMAL(38,8))=try_cast(raw_volume AS DECIMAL(32,8))
                    *(CASE WHEN volume_unit='share' THEN 1 ELSE 100 END))"""
    elif dataset == "交易状态":
        # 腾讯快照不能证明历史状态和风险标记已经取得。
        condition = " AND provider<>'tencent'"
    listing = db.execute(
        """SELECT list_date,delist_date FROM security_master WHERE symbol=%s AND business_date<=%s
           ORDER BY business_date DESC,updated_at DESC,id DESC LIMIT 1""", (symbol, end)
    ).fetchone()
    if not single:
        active = db.execute("SELECT list_date FROM a_share WHERE symbol=%s", (symbol,)).fetchone()
        if not active:
            return []
        listing = listing or active
    start = max(start, (listing or {}).get("list_date") or start)
    if (listing or {}).get("delist_date"):
        end = min(end, listing["delist_date"] - timedelta(days=1))
    if dataset == "日线":
        start = history_start(symbol, start)
    if start > end:
        return []
    days = set() if force else {
        row["day"]
        for row in db.facts(
            table,
            f'SELECT DISTINCT {column} AS day FROM "{table}" WHERE symbol=%s '
            f'AND {column} BETWEEN %s AND %s{condition}',
            (symbol, start, end),
            symbols={symbol}, lo=start, hi=end,
        )
    }
    if incremental and days:
        start = max(start, max(days) + timedelta(days=1-revision))
        if start > end:
            return []
        if revision:
            days.clear()
    halted = suspensions(db, [symbol], start, end) if dataset != "交易状态" else set()
    rows = db.execute(
        """SELECT business_date AS day,is_open FROM trade_calendar
           WHERE market=%s AND business_date BETWEEN %s AND %s ORDER BY business_date""",
        (symbol[:2], start, end),
    ).fetchall()
    if calendar:
        # 状态阶段可能临时补查了本地日历尚未收录的交易日。
        rows = [{"day": day, "is_open": calendar[day]} for day in sorted(calendar) if start <= day <= end]
    if single and not any(row["is_open"] is not None for row in rows):
        # 无日历仍允许用户首次手动取数。之后只扩展实收边界，内部缺口待日历补齐。
        if not days:
            return [(start, end)]
        # 无日历时，已请求区间可避免反复请求上市前和休市日；日历到齐后仍按实收查漏。
        key = "交易状态:baostock" if dataset == "交易状态" else dataset
        cursor = db.execute(
            """SELECT earliest_date,latest_date,requested_from FROM sync_cursor
               WHERE dataset=%s AND market=%s AND symbol=%s""", (key, symbol[:2], symbol)
        ).fetchone() or {}
        first = start if incremental else min(min(days), cursor.get("earliest_date") or end, cursor.get("requested_from") or end)
        last = max(max(days), cursor.get("latest_date") or start)
        return [(lo, hi) for lo, hi in (
            (start, first - timedelta(days=1)),
            (last + timedelta(days=1), end),
        ) if lo <= hi]
    ranges = []
    previous = None
    contiguous = False
    for row in rows:
        day = row["day"]
        if previous is None or (day - previous).days != 1:
            contiguous = False
        previous = day
        if day in days or (symbol, day) in halted or row["is_open"] is None:
            contiguous = False
        elif row["is_open"]:
            # 日线由来源适配器分页，其他数据集保留原有分片。
            if contiguous and (dataset == "日线" or (day - ranges[-1][0]).days < 600):
                ranges[-1] = (ranges[-1][0], day)
            else:
                ranges.append((day, day))
            contiguous = True
    return ranges


def sparse_ranges(db, dataset, symbol, start, end, cursor):
    """稀疏数据按请求水位补两端。低频数据保留最后一期以覆盖延迟披露。"""
    from .tables import table_name

    first, last = cursor
    if not first or not last or first > end or last < start:
        return [(start, end)]
    if first <= start and last >= end:
        return []
    if dataset == "复权因子":
        # 仅按该来源水位扩展，不能混用正式因子与估算值。
        return [(lo, hi) for lo, hi in (
            (start, first - timedelta(days=1)), (last + timedelta(days=1), end)
        ) if lo <= hi]
    table = table_name(dataset)
    anchors = db.execute(
        f'SELECT min(business_date) AS lo,max(business_date) AS hi FROM "{table}" '
        'WHERE symbol=%s AND business_date BETWEEN %s AND %s',
        (symbol, max(start, first), min(last, end)),
    ).fetchone()
    if not anchors["lo"] or anchors["lo"] == anchors["hi"] and first > start and last < end:
        return [(start, end)]
    # 扩档只取到原有首期，尾部从最近一期开始刷新，避免重拉中间已覆盖年度。
    ranges = []
    if first > start:
        ranges.append((start, anchors["lo"]))
    if last < end:
        ranges.append((anchors["hi"], end))
    return ranges

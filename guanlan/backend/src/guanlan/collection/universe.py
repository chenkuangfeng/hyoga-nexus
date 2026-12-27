"""沪深京共享行情。冻结范围只来自本地名录，日常调度只请求已确认的交易日。"""

from datetime import date, timedelta

from ..market.windows import start_date
from .catalog import available_markets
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


def targets(db, selection, end, initialize):
    """按来源能力和市场冻结执行对象，日常任务排除休市、未知日及已知停牌。"""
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
        if initialize or "交易状态" in selection["datasets"]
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


def missing(db, symbol: str, end: date, years: int, initialize: bool):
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
    start = max(start, (listing or {}).get("list_date") or start)
    bounds = {"lo": min(days, default=None), "hi": max(days, default=None)}
    rows = db.execute(
        """SELECT c.business_date AS day,c.is_open FROM trade_calendar c
        WHERE c.market=%s AND c.business_date BETWEEN %s AND %s""",
        (symbol[:2], start, end),
    )
    calendar = {r["day"]: {**r, "present": r["day"] in days} for r in rows}
    ranges = []
    # 休市日可跨过，不把已有交易日合并进补采窗口。每页少于腾讯 640 行上限。
    contiguous = False
    for i in range((end - start).days + 1):
        day = start + timedelta(days=i)
        r = calendar.get(day)
        if r and (r["present"] or (symbol, day) in suspended):
            contiguous = False
            continue
        if r and r["is_open"] is False:
            continue
        if not r or r["is_open"] is None:
            if bounds["lo"] and bounds["lo"] <= day <= bounds["hi"]:
                contiguous = False
                continue
            if day.weekday() >= 5:
                continue
        if contiguous and (day - ranges[-1][0]).days < 600:
            ranges[-1] = (ranges[-1][0], day)
        else:
            ranges.append((day, day))
        contiguous = True
    return ranges


MEMBERS = {"行业成员": "industry", "概念成员": "concept"}
EXTRAS = {"日线", "行情快照", "估值", "股本", "指标", "资金分档"}


def directory(db, selection, end):
    """按所选成员类别冻结最新观测日的板块名称，任一类别缺目录时拒绝派发。"""
    result = {}
    for dataset, kind in MEMBERS.items():
        if dataset not in selection["datasets"]:
            continue
        rows = db.execute(
            """SELECT DISTINCT name FROM board_catalog WHERE group_type=%s
               AND business_date=(SELECT max(business_date) FROM board_catalog
                   WHERE group_type=%s AND business_date<=%s)
               AND nullif(trim(name),'') IS NOT NULL ORDER BY name""",
            (kind, kind, end),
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


def recent_gaps(db, dataset: str, symbol: str, end: date):
    """定时更新只补近两周已开始采集的序列。首次采集限截止日，未知日不猜测。"""
    from .tables import table_name

    table = table_name(dataset)
    column = "day" if dataset == "日线" else "business_date"
    # 表名来自内置白名单。按实际业务日判断，防止首尾水位掩盖中间断档。
    facts = db.facts(
        table,
        f"""SELECT min({column}) AS first_day,
        array_agg({column}) FILTER (WHERE {column}>=%s) AS days FROM "{table}" WHERE symbol=%s AND {column}<=%s""",
        (end - timedelta(days=13), symbol, end),
        symbols={symbol},
        hi=end,
    ).fetchone()
    start = max(end - timedelta(days=13), facts["first_day"] or end)
    halted = suspensions(db, [symbol], start, end) if dataset != "交易状态" else set()
    rows = db.execute(
        """SELECT c.business_date AS day
        FROM trade_calendar c WHERE c.market=%s AND c.is_open AND c.business_date BETWEEN %s AND %s
        ORDER BY c.business_date""",
        (symbol[:2], start, end),
    )
    ranges = []
    for row in rows:
        day = row["day"]
        if (symbol, day) in halted or day in (facts["days"] or []):
            continue
        if ranges and ranges[-1][1] + timedelta(days=1) == day:
            ranges[-1] = (ranges[-1][0], day)
        else:
            ranges.append((day, day))
    return ranges

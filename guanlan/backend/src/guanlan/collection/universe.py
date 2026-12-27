"""沪深京共享行情。冻结范围只来自本地名录，日常调度只请求已确认的交易日。"""

from datetime import date, timedelta

from ..market.windows import start_date
from .catalog import available_markets


def targets(db, selection, end, initialize):
    """按来源能力和市场冻结执行对象，日常任务排除休市、未知日及已知停牌。"""
    rows = db.execute(
        """SELECT a.symbol,a.market FROM a_share a
           WHERE market=ANY(%s) AND (%s OR (
             EXISTS (SELECT FROM trade_calendar c WHERE c.market=a.market
                     AND c.business_date=%s AND c.is_open)
             AND (%s OR NOT EXISTS (SELECT FROM security_status s WHERE s.symbol=a.symbol
                     AND s.business_date=%s AND s.suspended))))
           ORDER BY a.symbol""",
        (
            selection["exchanges"],
            initialize,
            end,
            "交易状态" in selection["datasets"],
            end,
        ),
    ).fetchall()
    symbols = [
        r["symbol"]
        for r in rows
        if any(
            r["market"] in available_markets(selection["source"], ds)
            for ds in selection["datasets"]
        )
    ]
    return symbols


def status(db, exchanges, end):
    """逐市场报告最近已确认交易日的实收率，未知日历与空名录不显示为完整。"""
    return db.execute(
        """WITH days AS (
          SELECT m AS market,max(business_date) FILTER(WHERE is_open) AS day,
                 bool_or(business_date=%s AND is_open IS NOT NULL) AS known
          FROM unnest(%s::text[]) m LEFT JOIN trade_calendar c ON c.market=m AND business_date<=%s
          GROUP BY m)
        SELECT d.market,d.day,d.known,count(a.symbol) AS total,
          count(a.symbol) FILTER (WHERE NOT coalesce(s.suspended,false)) AS expected,
          count(b.symbol) FILTER (WHERE NOT coalesce(s.suspended,false)) AS received
        FROM days d LEFT JOIN a_share a ON a.market=d.market AND (a.list_date IS NULL OR a.list_date<=d.day)
        LEFT JOIN security_status s ON s.symbol=a.symbol AND s.business_date=d.day
        LEFT JOIN daily_bar b ON b.symbol=a.symbol AND b.day=d.day AND b.adjust='none'
        GROUP BY d.market,d.day,d.known ORDER BY d.market""",
        (end, exchanges, end),
    ).fetchall()


def missing(db, symbol: str, end: date, years: int, initialize: bool):
    """按实际日线和日历算缺口。无日历的历史允许首次回填，已覆盖区间按已知开市日补洞。"""
    if not initialize:
        found = db.execute(
            """SELECT 1 FROM daily_bar WHERE symbol=%s AND day=%s AND adjust='none'
            UNION ALL SELECT 1 FROM security_status WHERE symbol=%s AND business_date=%s AND suspended""",
            (symbol, end, symbol, end),
        ).fetchone()
        return [] if found else [(end, end)]
    start = start_date(end, years)
    bounds = db.execute(
        """SELECT min(day) AS lo,max(day) AS hi,
        (SELECT list_date FROM a_share WHERE symbol=%s) AS listed
        FROM daily_bar WHERE symbol=%s AND adjust='none' AND day BETWEEN %s AND %s""",
        (symbol, symbol, start, end),
    ).fetchone()
    start = max(start, bounds["listed"] or start)
    rows = db.execute(
        """SELECT c.business_date AS day,c.is_open,b.day IS NOT NULL AS present,
        coalesce(s.suspended,false) AS suspended FROM trade_calendar c
        LEFT JOIN daily_bar b ON b.symbol=%s AND b.day=c.business_date AND b.adjust='none'
        LEFT JOIN security_status s ON s.symbol=%s AND s.business_date=c.business_date
        WHERE c.market=%s AND c.business_date BETWEEN %s AND %s""",
        (symbol, symbol, symbol[:2], start, end),
    )
    calendar = {r["day"]: r for r in rows}
    ranges = []
    # 休市日可跨过，不把已有交易日合并进补采窗口。每页少于腾讯 640 行上限。
    contiguous = False
    for i in range((end - start).days + 1):
        day = start + timedelta(days=i)
        r = calendar.get(day)
        if r and (r["present"] or r["suspended"]):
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
EXTRAS = {"估值", "股本", "指标", "资金分档"}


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

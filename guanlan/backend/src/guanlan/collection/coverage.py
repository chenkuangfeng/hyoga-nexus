"""按浏览权限核对实际入库范围。只读本地业务表，不从请求水位推测完整性。"""

from collections import Counter
from datetime import date, datetime, timedelta

from psycopg import Connection

from ..market.windows import ZONE, cutoff
from .catalog import DERIVED, FEEDS, OWNERS, SOURCES, available_markets
from .public_catalog import THS_DATASETS
from .query import browse_scope
from .status import suspensions
from .tables import table_name


def daily_gaps(db: Connection, scope: dict) -> dict | None:
    """仅核对范围内单股。日历缺失单列，停牌资料不全时只能识别疑似缺口。"""
    symbol = scope["filter"]
    market = symbol.partition(".")[0]
    if (
        not symbol
        or market not in scope["markets"]
        or (scope["symbols"] and symbol not in scope["symbols"])
    ):
        return None
    args = {
        **scope,
        "market": market,
        "hi": min(scope["hi"], cutoff(datetime.now(ZONE))),
    }
    # 同一代码可能先后指向不同挂牌。按上市日归并观测，不能填平退市到重新上市的间隔。
    listings = db.execute(
        """SELECT DISTINCT ON (list_date) list_date,delist_date FROM security_master
           WHERE symbol=%(filter)s AND (list_date IS NOT NULL OR delist_date IS NOT NULL)
           ORDER BY list_date, business_date DESC,id DESC""",
        args,
    ).fetchall()
    periods = []
    for listing in listings or [{}]:
        lo = max(args["lo"], listing.get("list_date") or date.min)
        hi = min(args["hi"], listing.get("delist_date") or date.max)
        if lo <= hi:
            periods.append((lo, hi))
    windows: list[tuple[date, date]] = []
    for lo, hi in sorted(periods):
        if windows and lo <= windows[-1][1]:
            windows[-1] = (windows[-1][0], max(hi, windows[-1][1]))
        else:
            windows.append((lo, hi))
    present = {
        r["day"]
        for r in db.facts(
            "daily_bar",
            "SELECT day FROM daily_bar WHERE symbol=? AND day BETWEEN ? AND ?",
            (symbol, args["lo"], args["hi"]),
            symbols={symbol},
            lo=args["lo"],
            hi=args["hi"],
        )
    }
    rows = db.execute(
        """SELECT c.business_date AS day,c.is_open
           FROM trade_calendar c
           WHERE c.market=%(market)s AND c.business_date BETWEEN %(lo)s AND %(hi)s
           ORDER BY c.business_date DESC""",
        args,
    ).fetchall()
    halted = suspensions(db, [symbol], args["lo"], args["hi"])
    for row in rows:
        row["suspended"] = (symbol, row["day"]) in halted
        row["present"] = row["day"] in present
    rows = [r for r in rows if any(lo <= r["day"] <= hi for lo, hi in windows)]
    missing = [
        r["day"]
        for r in rows
        if r["is_open"] and not r["present"] and not r["suspended"]
    ]
    known = sum(r["is_open"] is not None for r in rows)
    return {
        "missing": missing,
        "unknown": max(0, sum((hi - lo).days + 1 for lo, hi in windows) - known),
        "open_days": sum(bool(r["is_open"]) for r in rows),
        "expected": sum(bool(r["is_open"]) and not r["suspended"] for r in rows),
        "can_repair": scope["source"] != "csv" and not scope.get("universe"),
    }


def _calendar_rows(db: Connection, args: dict) -> list[dict]:
    """按自然日核对本地日历。没有开休市标记的记录计入实收，但不能证明覆盖。"""
    if args["filter"] or args["symbols"] or args["offset"]:
        return []
    rows = db.execute(
        """SELECT m.market, '' AS symbol, count(c.calendar_date) AS records,
                  min(c.calendar_date) AS first, max(c.calendar_date) AS last,
                  array_agg(DISTINCT c.provider) FILTER (WHERE c.provider IS NOT NULL) AS sources,
                  array_agg(DISTINCT c.calendar_date ORDER BY c.calendar_date)
                      FILTER (WHERE c.is_open IS NOT NULL) AS known,
                  count(DISTINCT c.calendar_date) FILTER (WHERE c.is_open) AS open_days,
                  count(*) OVER() AS total
           FROM unnest(%(markets)s::text[]) AS m(market)
           LEFT JOIN trade_calendar c ON c.market=m.market
             AND c.calendar_date BETWEEN %(lo)s AND %(hi)s
           GROUP BY m.market ORDER BY records, m.market""",
        args,
    ).fetchall()
    step = timedelta(days=1)
    for row in rows:
        known = row.pop("known") or []
        cursor = args["lo"]
        ranges = []
        for day in known:
            if cursor < day:
                ranges.append([cursor, day - step])
            cursor = day + step
        if cursor <= args["hi"]:
            ranges.append([cursor, args["hi"]])
        row["closed_days"] = len(known) - row["open_days"]
        row["unknown_days"] = (args["hi"] - args["lo"]).days + 1 - len(known)
        row["missing_ranges"] = ranges
    return rows


def report(
    db: Connection,
    dataset: str,
    symbol: str,
    lower: date | None,
    upper: date | None,
    page: int,
    universe: bool = False,
) -> dict:
    """按市场、证券分页汇总，保留计划内零记录证券。失败尝试按所属任务组统计。"""
    args = browse_scope(db, dataset, symbol, lower, upper, page, universe)
    if universe and args:
        args["universe"] = True
    if not args:
        return {"rows": [], "total": 0, "failures": [], "source_status": [], "gaps": None}
    if args["lo"] > args["hi"]:
        return {"rows": [], "total": 0, "failures": [], "source_status": [], "gaps": None}
    table = table_name(dataset)
    daily = dataset == "日线"
    market = "split_part(symbol,'.',1)" if daily else "market"
    day = "day" if daily else "business_date"
    subjects = "AND subject=ANY(%(subjects)s)" if args["subjects"] else ""
    if dataset in THS_DATASETS:
        subjects += " AND provider='ths'"
    # 表名由字典白名单决定。公共表按实收主体展示，不展开证券字典。
    if dataset == "日历":
        rows = _calendar_rows(db, args)
    else:
        rows = db.facts(
            table,
            f"""WITH facts AS (
                  SELECT {market} AS market,symbol,{day} AS day,provider FROM "{table}"
                  WHERE {market}=ANY(%(markets)s) AND {day} BETWEEN %(lo)s AND %(hi)s
                  AND (coalesce(array_length(%(symbols)s::text[],1),0)=0 OR symbol=ANY(%(symbols)s::text[]))
                  AND (%(filter)s='' OR symbol=%(filter)s)
                  {subjects}
                  UNION ALL
                  SELECT split_part(s,'.',1),s,NULL,NULL FROM unnest(%(symbols)s::text[]) a(s)
                  WHERE split_part(s,'.',1)=ANY(%(markets)s) AND (%(filter)s='' OR s=%(filter)s)
                )
                SELECT market,symbol,min(day) AS first,max(day) AS last,count(day) AS records,
                       array_agg(DISTINCT provider) FILTER (WHERE provider IS NOT NULL) AS sources,
                       count(*) OVER() AS total
                FROM facts GROUP BY market,symbol ORDER BY count(day),market,symbol
                LIMIT 50 OFFSET %(offset)s""",
            args,
            symbols=args["symbols"] or None,
            lo=args["lo"],
            hi=args["hi"],
        ).fetchall()
    failures = Counter()
    attempts = Counter()
    latest = {}
    providers = {"local"} if dataset in DERIVED else {p for p in FEEDS if available_markets(p, dataset)}
    for job in db.execute(
        """SELECT result,finished_at FROM job WHERE schedule_code=ANY(%s) AND finished_at IS NOT NULL
           ORDER BY finished_at DESC,id DESC LIMIT 20""",
        (
            sorted(
                OWNERS[dataset] & {"universe", "quotes"}
                if universe
                else OWNERS[dataset] - {"universe", "quotes"}
            ),
        ),
    ):
        # 任务按结束时间倒序，组内按原执行顺序的逆序取最近一次。
        for item in reversed(job["result"] or []):
            if dataset in THS_DATASETS and item.get("dataset") != dataset:
                continue
            for attempt in reversed(item.get("attempts", [])):
                provider = attempt["provider"]
                if dataset in THS_DATASETS and provider != "ths":
                    continue
                providers.add(provider)
                attempts[provider] += 1
                latest.setdefault(provider, {
                    "finished_at": job["finished_at"], "error": attempt.get("error"),
                })
                if attempt.get("error"):
                    failures[attempt["provider"]] += 1
    cooling = {
        row["vendor"]: row["retry_at"]
        for row in db.execute(
            "SELECT vendor,retry_at FROM source_cooldown WHERE retry_at>clock_timestamp()"
        )
    }
    return {
        "source_status": [
            {"provider": p, "name": SOURCES.get(p, p), "attempts": attempts[p],
             "failures": failures[p], "latest": latest.get(p), "retry_at": cooling.get(p)}
            for p in sorted(providers)
        ],
        "rows": rows,
        "total": rows[0]["total"] if rows else 0,
        "failures": [{"provider": p, "count": n} for p, n in failures.most_common()],
        "gaps": daily_gaps(db, args) if daily and args["filter"] else None,
        "lower": args["lo"],
        "upper": args["hi"],
    }

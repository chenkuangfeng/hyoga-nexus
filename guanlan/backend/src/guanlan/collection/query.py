"""授权浏览，仅返回当前任务范围内的本地记录。"""

from datetime import date, datetime

from fastapi import HTTPException

from ..market.windows import ZONE, start_date
from .catalog import GROUPS, OWNER, PUBLIC, SCHEMA, SOURCES, markets


def catalog(verified):
    """提供统一的前端选项、公示来源状态与字段标签。"""
    return {
        "names": SOURCES,
        "public": sorted(PUBLIC),
        "groups": {k: v.split() for k, v in GROUPS.items()},
        "online_groups": {
            k: [ds for ds in v.split() if markets("auto", ds)]
            for k, v in GROUPS.items()
        },
        "options": {
            ds: {p: markets(p, ds) for p in SOURCES if markets(p, ds)} for ds in OWNER
        },
        "verified": [f"tencent:日线:{m}" for m in markets("tencent", "日线")]
        + (verified.split(",") if verified else []),
        "fields": {ds: SCHEMA[ds]["fields"] for ds in OWNER},
    }


def records(
    db,
    dataset: str,
    symbol: str,
    lower: date | None,
    upper: date | None,
    page: int,
    history: bool,
):
    """筛选后分页，修订视图显示全部版本。"""
    if (
        dataset not in OWNER
        or not 1 <= page <= 1000000
        or lower
        and upper
        and lower > upper
    ):
        raise HTTPException(422, "invalid_input")
    scope = (
        db.execute(
            "SELECT schedule_config FROM schedule_task WHERE code=%s FOR SHARE",
            (OWNER[dataset],),
        )
        .fetchone()["schedule_config"]
        .get("collection")
    )
    if not scope or dataset not in scope["datasets"]:
        return {"total": 0, "rows": [], "configured": False}
    today = datetime.now(ZONE).date()
    effective_markets = scope.get("markets") or markets(scope["source"], dataset)
    explicit_symbols = scope.get("symbols") or []
    if explicit_symbols:
        effective_symbols = explicit_symbols
    elif dataset in PUBLIC or scope["source"] == "csv":
        effective_symbols = []
    else:
        effective_symbols = [
            r["symbol"]
            for r in db.execute(
                "SELECT symbol FROM watchlist_item ORDER BY symbol"
            ).fetchall()
        ]
        if not effective_symbols:
            return {"total": 0, "rows": [], "configured": True}
    args = {
        "ds": dataset,
        "markets": effective_markets,
        "symbols": effective_symbols,
        "source": scope["source"],
        "filter": symbol.strip().upper(),
        "lo": max(lower or date.min, start_date(today, scope["years"])),
        "hi": min(upper or today, today),
        "offset": (page - 1) * 50,
    }
    # 日线独立存储在专用结构化表 daily_bar，所有来源均直接从此表读取。
    if dataset == "日线":
        base = """SELECT -row_number() OVER (ORDER BY b.symbol,b.day,b.provider,b.fetched_at) AS id,
            b.symbol,split_part(b.symbol,'.',1) AS market,b.day AS business_date,
            b.provider,row_number() OVER (PARTITION BY b.symbol,b.day,b.provider ORDER BY b.fetched_at) AS revision,
            b.fetched_at,b.job_id,jsonb_strip_nulls(jsonb_build_object(
              'security_id',b.symbol,'trade_date',b.day,
              'open',b.opening,'high',b.high,'low',b.low,'close',b.closing,
              'previous_close',b.previous_close,'reference_price',b.reference_price,
              'raw_volume',b.raw_volume,'volume_unit',b.volume_unit,'volume',b.volume,
              'amount',b.amount,'turnover',b.turnover,'turnover_basis',b.turnover_basis,
              'change',b.change,'change_pct',b.change_pct,'amplitude',b.amplitude,
              'adjust',b.adjust,'currency',b.currency
            )) AS body
            FROM daily_bar b
            WHERE split_part(b.symbol,'.',1)=ANY(%(markets)s)
              AND (b.provider=%(source)s OR (%(source)s='auto' AND b.provider<>'csv')
                   OR (%(source)s='tencent' AND b.provider LIKE 'tencent%%'))
              AND (cardinality(%(symbols)s::text[])=0 OR b.symbol=ANY(%(symbols)s::text[]))
              AND (%(filter)s='' OR b.symbol=%(filter)s)
              AND b.day BETWEEN %(lo)s AND %(hi)s"""
        if not history:
            base = (
                "SELECT DISTINCT ON (symbol,business_date,provider) * FROM ("
                + base
                + ") versions ORDER BY symbol,business_date,provider,fetched_at DESC"
            )
        query = f"FROM ({base}) entries"
        total = db.execute("SELECT count(*) AS n " + query, args).fetchone()["n"]
        rows = db.execute(
            "SELECT id,symbol,market,business_date,provider,revision,fetched_at,job_id,body "
            + query
            + " ORDER BY business_date DESC,id DESC LIMIT 50 OFFSET %(offset)s",
            args,
        ).fetchall()
        return {"total": total, "rows": rows, "configured": True}

    query = """FROM collected c WHERE dataset=%(ds)s AND market=ANY(%(markets)s) AND (provider=%(source)s OR (%(source)s='auto' AND provider<>'csv'))
             AND (cardinality(%(symbols)s::text[])=0 OR symbol=ANY(%(symbols)s::text[]))
             AND (%(filter)s='' OR symbol=%(filter)s)
             AND business_date BETWEEN %(lo)s AND %(hi)s"""
    if not history:
        query += """ AND NOT EXISTS (SELECT 1 FROM collected n WHERE
             (n.dataset,n.market,n.provider,n.identity_key)=(c.dataset,c.market,c.provider,c.identity_key)
             AND n.revision>c.revision)"""
    total = db.execute("SELECT count(*) AS n " + query, args).fetchone()["n"]
    rows = db.execute(
        "SELECT id,symbol,market,business_date,provider,revision,fetched_at,job_id,body "
        + query
        + " ORDER BY business_date DESC,id DESC LIMIT 50 OFFSET %(offset)s",
        args,
    ).fetchall()
    return {"total": total, "rows": rows, "configured": True}

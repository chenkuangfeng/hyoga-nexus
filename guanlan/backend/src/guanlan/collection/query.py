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
        "options": {
            ds: {p: markets(p, ds) for p in SOURCES if markets(p, ds)} for ds in OWNER
        },
        "verified": verified.split(",") if verified else [],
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
    args = {
        "ds": dataset,
        "markets": scope["markets"],
        "symbols": scope["symbols"],
        "source": scope["source"],
        "filter": symbol.strip().upper(),
        "lo": max(lower or date.min, start_date(today, scope["years"])),
        "hi": min(upper or today, today),
        "offset": (page - 1) * 50,
    }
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

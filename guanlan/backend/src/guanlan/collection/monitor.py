"""数据中心只读投影。按计划限定日线，数据库统计不触发任何上游请求。"""

from datetime import datetime

from fastapi import HTTPException

from ..market.windows import ZONE, cutoff
from ..warehouse import TABLES
from . import coverage, query
from .tables import DATASET_TABLES


def daily(db, universe, keyword, page, symbol, lower, upper):
    """分页核对已授权证券。明细只接受范围内的单一代码，空范围不展开。"""
    scope = query.browse_scope(db, "日线", symbol, lower, upper, page, universe)
    if not scope:
        return {"rows": [], "total": 0, "configured": False}
    scope["hi"] = min(scope["hi"], cutoff(datetime.now(ZONE)))
    if not universe:
        watch = {r["symbol"] for r in db.execute("SELECT symbol FROM watchlist_item")}
        scope["symbols"] = sorted(
            watch.intersection(scope["symbols"]) if scope["symbols"] else watch
        )
    if symbol:
        if symbol not in scope["symbols"] or symbol[:2] not in scope["markets"]:
            raise HTTPException(409, "scope_changed")
        return {
            "bars": db.facts(
                "daily_bar",
                """SELECT day,provider,opening,closing,high,low,previous_close,volume,raw_volume,
                      amount,turnover,change,change_pct,amplitude,currency,fetched_at
               FROM daily_bar WHERE symbol=%s AND day BETWEEN %s AND %s ORDER BY day DESC""",
                (symbol, scope["lo"], scope["hi"]),
                symbols={symbol},
            ).fetchall()
        }
    names = "a_share" if universe else "watchlist_item"
    rows = db.execute(
        f"""SELECT symbol,name,count(*) OVER() AS total FROM {names}
            WHERE symbol=ANY(%s) AND market=ANY(%s)
            AND strpos(lower(symbol || ' ' || coalesce(name,'')),lower(%s))>0
            ORDER BY symbol LIMIT 20 OFFSET %s""",
        (scope["symbols"], scope["markets"], keyword.strip(), (page - 1) * 20),
    ).fetchall()
    for row in rows:
        code = row["symbol"]
        gaps = coverage.daily_gaps(db, {**scope, "filter": code})
        row.update(gaps)
        row["can_repair"] = scope["source"] != "csv"
        row.update(
            db.facts(
                "daily_bar",
                """SELECT count(*) AS records,min(day) AS first,max(day) AS last
               FROM daily_bar WHERE symbol=%s AND day BETWEEN %s AND %s""",
                (code, scope["lo"], scope["hi"]),
                symbols={code},
            ).fetchone()
        )
    return {
        "rows": rows,
        "total": rows[0]["total"] if rows else 0,
        "configured": True,
        "lo": scope["lo"],
        "hi": scope["hi"],
        "repairable": scope["source"] != "csv",
    }


def report(db):
    """返回表容量、累计变更和最近三十个已结束任务的执行汇总。表名仅来自内置白名单。"""
    series = []
    for table in DATASET_TABLES.values():
        if table in TABLES:
            continue
        day, stamp = "business_date", "updated_at"
        series.append(
            f"""SELECT '{table}' AS tab,max({day}) AS latest,max({stamp}) AS modified FROM "{table}" """
        )
    tables = db.execute(
        """SELECT d.*,pg_total_relation_size(s.relid) AS bytes,
        s.n_tup_ins AS inserted,s.n_tup_upd AS updated FROM ("""
        + " UNION ALL ".join(series)
        + """) d
        JOIN pg_stat_user_tables s ON s.relname=d.tab AND s.schemaname=current_schema()
        UNION ALL
        SELECT tab,max(latest),max(modified),coalesce(sum(bytes),0)::bigint,
               max(p.inserted),max(p.updated)
        FROM unnest(%s::text[]) tab JOIN parquet_stats p ON p.dataset=tab LEFT JOIN parquet_file f ON f.dataset=tab GROUP BY tab
        ORDER BY bytes DESC""", (sorted(TABLES),)
    ).fetchall()
    names = {table: ds for ds, table in DATASET_TABLES.items()}
    recent = db.execute("""WITH jobs AS (
        SELECT id,result,finished_at FROM job WHERE kind='collection' AND finished_at IS NOT NULL
        ORDER BY finished_at DESC LIMIT 30)
        SELECT item->>'dataset' AS dataset,max(finished_at) AS synced,
        sum((item->>'written')::int) AS written,count(*) FILTER(WHERE item ? 'skipped') AS skipped,
        count(*) FILTER(WHERE item->>'error' IS NOT NULL) AS failed,
        array_agg(DISTINCT concat_ws(' · ',item#>>'{attempts,-1,provider}',item->>'error'))
            FILTER(WHERE item->>'error' IS NOT NULL) AS errors
        FROM jobs CROSS JOIN LATERAL jsonb_array_elements(result) item GROUP BY 1""").fetchall()
    stats = {r["dataset"]: r for r in recent}
    # 游标只代表已完成的请求，公开快照与本地派生没有游标时使用最后写入时间。
    cursors = {
        r["dataset"]: r["stamp"]
        for r in db.execute(
            """SELECT split_part(dataset, ':', 1) AS dataset, max(last_synced_at) AS stamp
               FROM sync_cursor GROUP BY 1"""
        )
    }
    for row in tables:
        row["dataset"] = names[row["tab"]]
        row.update(stats.get(row["dataset"], {}))
        stamps = [cursors.get(row["dataset"]), row["modified"]]
        row["last_sync"] = max((t for t in stamps if t), default=None)
    return tables

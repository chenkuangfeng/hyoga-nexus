"""数据中心只读投影。按计划限定日线，数据库统计不触发任何上游请求。"""

from fastapi import HTTPException

from ..warehouse import TABLES
from . import quality
from .catalog import OWNER
from .tables import DATASET_TABLES


def daily(
    db,
    keyword,
    page,
    symbol,
    lower,
    upper,
    market="",
    watch=False,
    issue="",
    worst=False,
    sector="",
    hit=None,
):
    """分页核对已授权证券。明细只接受范围内的单一代码，空范围不展开。"""
    scope = quality.scope_for(db, lower, upper, page)
    if not scope:
        return {"rows": [], "total": 0, "configured": False}
    codes = scope["symbols"].copy()
    if market:
        codes = {s for s in codes if s[:2] == market}
    watched = {r["symbol"] for r in db.execute("SELECT symbol FROM watchlist_item")}
    if watch:
        codes &= watched
    if sector:
        codes &= quality.sectors(db, codes).get(sector, set())
    if hit and (
        not scope["lo"] <= hit <= scope["hi"]
        or lower
        or upper
        or issue not in ("日线", "成交额")
    ):
        raise HTTPException(422, "invalid_input")
    if symbol:
        if hit:
            scope = {**scope, "lo": max(scope["lo"], hit), "hi": min(scope["hi"], hit)}
        if symbol not in codes or symbol[:2] not in scope["markets"]:
            raise HTTPException(409, "scope_changed")
        return {
            "quality": quality.inspect(db, scope, [symbol], True)[symbol],
            "watched": symbol in watched,
            "bars": db.facts(
                "daily_bar",
                """SELECT day,provider,opening,closing,high,low,previous_close,volume,raw_volume,
                      amount,turnover,change,change_pct,amplitude,currency,fetched_at
               FROM daily_bar WHERE symbol=%s AND day BETWEEN %s AND %s ORDER BY day DESC""",
                (symbol, scope["lo"], scope["hi"]),
                symbols={symbol},
            ).fetchall(),
        }
    if (issue or worst) and (lower or upper):
        raise HTTPException(422, "invalid_input")
    rows = db.execute(
        """SELECT a.symbol,a.name FROM a_share a
            WHERE a.symbol=ANY(%s)
            AND strpos(lower(symbol || ' ' || coalesce(name,'')),lower(%s))>0
            ORDER BY symbol""",
        (list(codes), keyword.strip()),
    ).fetchall()
    if issue or worst:
        cached = {r["symbol"]: r["metrics"] for r in quality.cached(db, scope)}

        def matches(code):
            m = cached.get(code)
            if not m:
                return False
            if hit:
                column = 1 if issue == "日线" else 2
                return any(
                    entry[0] == str(hit) and not entry[column] for entry in m["recent"]
                )
            if issue == "最新日线未到":
                return m["recent"] and not m["recent"][-1][1]
            if issue in ("低于80%", "80%至95%", "95%以上"):
                score = m["score"]
                return (
                    score is not None
                    and {
                        "低于80%": score < 80,
                        "80%至95%": 80 <= score < 95,
                        "95%以上": score >= 95,
                    }[issue]
                )
            if issue == "日历未知":
                return m["unknown"]
            if issue == "异常":
                return m["issues"] or m["uncertain"]
            if issue == "待核实":
                return m["uncertain"]
            return not issue or issue in m["issues"]

        rows = [r for r in rows if matches(r["symbol"])]
        if worst:
            rows.sort(
                key=lambda r: (
                    cached[r["symbol"]]["score"] is None,
                    cached[r["symbol"]]["score"],
                )
            )
    total = len(rows)
    rows = rows[(page - 1) * 20 : page * 20]
    if hit:
        scope = {**scope, "lo": max(scope["lo"], hit), "hi": min(scope["hi"], hit)}
    results = quality.inspect(db, scope, [r["symbol"] for r in rows])
    for row in rows:
        values = results[row["symbol"]]
        row.update(
            values,
            score=quality.compact(values)["score"],
            can_repair=scope["source"] != "csv",
        )
        row.pop("recent")
        row.pop("matrix")
    return {
        "rows": rows,
        "total": total,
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
        ORDER BY bytes DESC""",
        (sorted(TABLES - {"technical_score"}),),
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
               FROM collection_cursor GROUP BY 1"""
        )
    }
    for row in tables:
        row["dataset"] = names[row["tab"]]
        row["storage"] = "Parquet" if row["tab"] in TABLES else "PostgreSQL"
        row["group"] = OWNER[row["dataset"]]
        row.update(stats.get(row["dataset"], {}))
        stamps = [cursors.get(row["dataset"]), row["modified"]]
        row["last_sync"] = max((t for t in stamps if t), default=None)
    return tables

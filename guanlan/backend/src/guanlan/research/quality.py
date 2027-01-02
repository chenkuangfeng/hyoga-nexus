"""逐市场 P0 验收矩阵，实收、缺列和候选能力分开统计。"""

import csv
import io

from ..collection.catalog import FEEDS, PRIMARY_PLAN, SCHEMA, available_markets, markets
from ..collection.query import browse_scope
from ..collection.tables import table_name

DAILY = {
    "security_id": "symbol",
    "trade_date": "day",
    "open": "opening",
    "close": "closing",
}


def matrix(db):
    """只查询当前计划内的事实。列名、表名均取自打包的数据字典。"""
    for ds in sorted(PRIMARY_PLAN):
        spec = SCHEMA[ds]
        if spec["batch"] != "P0":
            continue
        scope = browse_scope(db, ds, "", None, None, 1)
        for market in markets("csv", ds):
            providers = [p for p in FEEDS if market in available_markets(p, ds)]
            record = {
                "dataset": ds,
                "market": market,
                "providers": "|".join(providers),
                "status": "unconfigured",
                "records": 0,
                "first": None,
                "last": None,
                "sources": None,
            }
            fields = {k: DAILY.get(k, k) if ds == "日线" else k for k in spec["fields"]}
            counts = {}
            if scope and market in scope["markets"]:
                table = table_name(ds)
                day = "day" if ds == "日线" else "business_date"
                exchange = "split_part(symbol,'.',1)" if ds == "日线" else "market"
                columns = ",".join(
                    f'count("{col}") AS "{key}"' for key, col in fields.items()
                )
                counts = db.facts(
                    table,
                    f"""SELECT count(*) AS records,min({day}) AS first,max({day}) AS last,
                       string_agg(DISTINCT provider,'|' ORDER BY provider) AS sources,{columns}
                       FROM "{table}" WHERE {exchange}=%(market)s AND {day} BETWEEN %(lo)s AND %(hi)s
                       AND (coalesce(array_length(%(symbols)s::text[],1),0)=0 OR symbol=ANY(%(symbols)s::text[]))""",
                    {**scope, "market": market},
                ).fetchone()
                for k in ("records", "first", "last", "sources"):
                    record[k] = counts.pop(k)
                record["status"] = "observed" if record["records"] else "empty"
            for key, col in fields.items():
                name, unit, rule = spec["fields"][key]
                yield {
                    **record,
                    "field": key,
                    "column": col,
                    "label": name,
                    "unit": unit,
                    "rule": rule,
                    "present": counts.get(key, 0),
                    "missing": record["records"] - counts.get(key, 0),
                }


def export(db):
    """输出 UTF-8 CSV，不包含自选代码、原始响应或凭据。"""
    stream = io.StringIO()
    rows = list(matrix(db))
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return "\ufeff" + stream.getvalue()

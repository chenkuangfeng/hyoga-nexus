"""在独立质量计划内核对全部已入库的来源。每次只查询一个逻辑表。"""

from psycopg.types.json import Jsonb

from .catalog import SCHEMA
from .tables import DATASET_TABLES

BAR = {
    "security_id": "symbol",
    "trade_date": "day",
    "open": "opening",
    "close": "closing",
}


def _statement(dataset: str) -> str:
    """只用服务端字典选择业务键和必填列，日线使用仓库物理列名。"""
    spec = SCHEMA[dataset]
    required = set(spec["keys"]) | {
        k for k, (_, _, rule) in spec["fields"].items() if rule in ("必填", "键必填")
    }
    daily = dataset == "日线"
    market, day = ("left(symbol,2)", "day") if daily else ("market", "business_date")
    missing = []
    for field in sorted(required):
        column = BAR.get(field, field) if daily else field
        if field == "adjust" or spec["fields"][field][1] == "文本":
            missing.append(f'''NULLIF(trim("{column}"),'') IS NULL''')
        else:
            missing.append(f'"{column}" IS NULL')
    return f"""SELECT provider,{market} AS venue,count(*) AS records,
        cast(min({day}) as varchar) AS first_day,cast(max({day}) as varchar) AS last_day,
        count(*) FILTER (WHERE {" OR ".join(missing) or "false"}) AS invalid
        FROM "{DATASET_TABLES[dataset]}" GROUP BY 1,2"""


def scan(db, heartbeat):
    """在质量批次的一致性快照内聚合全部表，任一失败使整批回滚。"""
    results = {}
    for index, (dataset, table) in enumerate(DATASET_TABLES.items()):
        if index % 10 == 0:
            heartbeat()
        try:
            results[dataset] = list(db.facts(table, _statement(dataset)))
        except Exception as exc:
            raise RuntimeError(f"来源核查失败 · {dataset}") from exc
    db.execute(
        """INSERT INTO source_quality_snapshot(metrics) VALUES(%s)
        ON CONFLICT(singleton) DO UPDATE SET metrics=excluded.metrics,
        checked_at=excluded.checked_at""",
        (Jsonb(results),),
    )
    return results

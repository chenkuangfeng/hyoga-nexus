"""在独立质量计划内核对全部已入库的来源。每次只查询一个逻辑表。"""

import logging

from psycopg.types.json import Jsonb

from ..config import Settings
from .catalog import SCHEMA
from .tables import DATASET_TABLES

logger = logging.getLogger(__name__)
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


def scan(cfg: Settings) -> None:
    """逐表释放读事务。失败独立标记，全部处理后在一个事务发布，不把错误当空表。"""
    results = {}
    for dataset, table in DATASET_TABLES.items():
        try:
            with cfg.db() as db:
                results[dataset] = list(db.facts(table, _statement(dataset)))
        except Exception as exc:  # noqa: BLE001 -- 隔离坏文件及单表查询失败，不输出业务内容
            logger.warning("来源检查失败 %s (%s)", dataset, type(exc).__name__)
            results[dataset] = None
    with cfg.db() as db:
        db.execute(
            """INSERT INTO source_quality_snapshot(metrics) VALUES(%s)
            ON CONFLICT(singleton) DO UPDATE SET metrics=excluded.metrics,
            checked_at=excluded.checked_at""",
            (Jsonb(results),),
        )

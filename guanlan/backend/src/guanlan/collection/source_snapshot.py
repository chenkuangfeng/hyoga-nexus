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


def _check_progress(db, results):
    """比对市场实收边界与本地事实。连续自然日只适用于日历，事件类不推断缺报。"""
    from .cursors import POLICY

    # 多来源按业务主键覆盖。完整性按同市场全部来源判定，异常归到最后记账的来源。
    calendar_gaps = {
        r["market"]: r["gaps"]
        for r in db.execute(
            """SELECT c.market,count(*) AS gaps FROM collection_cursor c
        CROSS JOIN LATERAL generate_series(0,c.checked_until-c.checked_from) n
        LEFT JOIN trade_calendar t ON t.market=c.market AND t.business_date=c.checked_from+n
        WHERE c.dataset='日历' AND c.symbol='' AND t.is_open IS NULL GROUP BY c.market"""
        )
    }
    for row in db.execute(
        """SELECT split_part(dataset,':',1) AS ds,market,provider,
        min(earliest_date) AS first,max(latest_date) AS last
        FROM collection_cursor WHERE provider IS NOT NULL AND earliest_date IS NOT NULL
        GROUP BY 1,2,3"""
    ):
        ds, market, provider = row["ds"], row["market"], row["provider"]
        if ds not in results or POLICY[ds] == "live":
            continue
        venues = [r for r in results[ds] if r["venue"] == market]
        # 当前表日期表示加入或最后变更。刷新未产生改动时，日期早于水位是正常的。
        if ds in ("行业成员", "概念成员"):
            table = DATASET_TABLES[ds]
            missing = db.execute(
                f"""SELECT count(*) n FROM collection_cursor c
                WHERE c.dataset=%s AND c.market=%s AND c.provider=%s AND c.row_count>0
                AND NOT EXISTS(SELECT FROM "{table}" m WHERE m.symbol=c.symbol
                    AND m.provider=c.provider)""",
                (ds, market, provider),
            ).fetchone()["n"]
            mismatch = bool(missing)
        elif ds in ("板块目录", "证券"):
            mismatch = not venues
        else:
            mismatch = (
                not venues
                or min(r["first_day"] for r in venues) > str(row["first"])
                or (max(r["last_day"] for r in venues) < str(row["last"]))
            )
        gaps = calendar_gaps.get(market, 0) if ds == "日历" else 0
        if not mismatch and not gaps:
            continue
        record = next((r for r in venues if r["provider"] == provider), None)
        if record is None:
            record = {
                "provider": provider,
                "venue": market,
                "records": 0,
                "invalid": 0,
                "first_day": None,
                "last_day": None,
            }
            results[ds].append(record)
        if ds in ("行业成员", "概念成员"):
            record["missing_members"] = missing
        record.update(boundary_mismatch=mismatch, calendar_gaps=gaps)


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
    _check_progress(db, results)
    db.execute(
        """INSERT INTO source_quality_snapshot(metrics) VALUES(%s)
        ON CONFLICT(singleton) DO UPDATE SET metrics=excluded.metrics,
        checked_at=excluded.checked_at""",
        (Jsonb(results),),
    )
    return results

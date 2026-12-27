"""永久清理一代自选归档，仅在调用方的认证事务内执行。"""

from datetime import datetime

from psycopg import Connection, sql
from psycopg.types.json import Jsonb

from .collection.tables import DATASET_TABLES
from .service import audit
from .warehouse import TABLES
from .watchlist import _lock_symbol


class ArchiveBusy(Exception):
    """在途任务持有该股的冻结范围，必须先结束任务。"""


def _clean_jobs(db: Connection, symbol: str) -> list[int]:
    """返回待删单股任务 ID，混合任务只移除目标代码及其结果行，保留其他股票引用的作业 ID。"""
    rows = db.execute(
        """SELECT id, payload, result, state FROM job
           WHERE payload->>'stock_symbol'=%(s)s OR payload#>>'{repair,symbol}'=%(s)s
              OR payload->'symbols' ? %(s)s OR payload->'watchlist_symbols' ? %(s)s
              OR payload#>'{selection,symbols}' ? %(s)s
              OR strpos(result::text, %(s)s)>0
           ORDER BY id FOR UPDATE""",
        {"s": symbol},
    ).fetchall()
    dedicated = []
    for row in rows:
        payload = row["payload"]
        if row["state"] in ("queued", "running"):
            raise ArchiveBusy
        if (payload.get("stock_symbol") == symbol
                or payload.get("repair", {}).get("symbol") == symbol
                or payload.get("symbols") == [symbol] and payload.get("dataset") == "行情快照"):
            dedicated.append(row["id"])
            continue
        if "repairs" in payload and "market_symbols" not in payload:
            payload["repairs"] = [r for r in payload["repairs"] if r["symbol"] != symbol]
        for scope in (payload, payload.get("selection", {})):
            for key in ("symbols", "watchlist_symbols"):
                if symbol in (scope.get(key) or []):
                    scope[key] = [s for s in scope[key] if s != symbol]
        result = row["result"]
        if isinstance(result, list):
            result = [
                item for item in result
                if not isinstance(item, dict)
                or str(item.get("symbol", "")).split(" · ")[0] != symbol
            ]
            for item in result:
                if isinstance(item, dict) and isinstance(item.get("failed"), list):
                    item["failed"] = [s for s in item["failed"] if s != symbol]
        db.execute(
            "UPDATE job SET payload=%s,result=%s WHERE id=%s",
            (Jsonb(payload), Jsonb(result) if result is not None else None, row["id"]),
        )
    return dedicated


def _clean_legacy_scopes(db: Connection, symbol: str) -> None:
    """旧版显式清单清空时停用计划，避免空数组回退为全自选或全市场。"""
    db.execute("UPDATE pool SET symbols=symbols-%s::text WHERE symbols ? %s", (symbol, symbol))
    for table, key in (("schedule_task", "collection"), ("retired_schedule", "scope")):
        rows = db.execute(
            sql.SQL("""SELECT code,schedule_config FROM {}
                       WHERE schedule_config->%s::text->'symbols' ? %s FOR UPDATE""")
            .format(sql.Identifier(table)), (key, symbol),
        ).fetchall()
        for row in rows:
            config = row["schedule_config"]
            remaining = [s for s in config[key]["symbols"] if s != symbol]
            if remaining:
                config[key]["symbols"] = remaining
            else:
                del config[key]
            db.execute(
                sql.SQL("""UPDATE {} SET schedule_config=%s,enabled=enabled AND %s
                           WHERE code=%s""").format(sql.Identifier(table)),
                (Jsonb(config), bool(remaining), row["code"]),
            )


def purge_archive(db: Connection, symbol: str, archived_at: datetime) -> bool:
    """仅删除指定归档版本。版本失效返回 False，任务冲突抛 ArchiveBusy 并回滚。"""
    _lock_symbol(db, symbol)
    if not db.execute(
        """DELETE FROM watchlist_archive WHERE symbol=%s AND archived_at=%s
           AND NOT EXISTS (SELECT FROM watchlist_item WHERE symbol=%s)""",
        (symbol, archived_at, symbol),
    ).rowcount:
        return False
    db.execute("DELETE FROM security_quality_summary WHERE symbol=%s", (symbol,))
    _clean_legacy_scopes(db, symbol)
    dedicated = _clean_jobs(db, symbol)
    shared = (
        db.execute("SELECT FROM shared_security WHERE symbol=%s", (symbol,)).fetchone()
        is not None
    )
    protected = (
        {
            "security_master",
            "daily_bar",
            "adjust_factor",
            "security_status",
        }
        if shared
        else set()
    )
    extra = [
        row["dataset"]
        for row in db.execute(
            "SELECT dataset FROM shared_dataset WHERE symbol=%s", (symbol,)
        )
    ]
    protected.update(DATASET_TABLES[ds] for ds in extra)
    # 业务表的删除触发器也写研究修订，必须最后清理修订，不能先删后留副本。
    for table in (*DATASET_TABLES.values(), "sync_cursor", "research_hit", "technical_score", "score_progress"):
        if table in protected:
            continue
        if shared and table == "sync_cursor":
            db.execute(
                "DELETE FROM sync_cursor WHERE symbol=%s AND dataset <> ALL(%s)",
                (
                    symbol,
                    [
                        "日线",
                        "复权因子",
                        "复权因子:back_close_ratio",
                        "交易状态",
                        "交易状态:baostock",
                        *extra,
                    ],
                ),
            )
            continue
        if table in TABLES:
            db.remove(table, symbol)
        else:
            db.execute(
                sql.SQL("DELETE FROM {} WHERE symbol=%s").format(sql.Identifier(table)),
                (symbol,),
            )
    db.execute("DELETE FROM research_revision WHERE symbol=%s", (symbol,))
    # 先释放业务表的 job_id 外键，再移除专属任务。
    if dedicated and shared:
        for table in protected:
            refs = db.facts(
                table,
                f'SELECT DISTINCT job_id FROM "{table}" WHERE symbol=%s',
                (symbol,),
                symbols={symbol},
            )
            keep = {r["job_id"] for r in refs}
            dedicated = [j for j in dedicated if j not in keep]
    if dedicated:
        db.execute("DELETE FROM job WHERE id=ANY(%s)", (dedicated,))
    audit(db, "watchlist_purged")
    return True

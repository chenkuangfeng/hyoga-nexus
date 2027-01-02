"""永久清理一代自选归档，仅在调用方的认证事务内执行。"""

from datetime import datetime

from psycopg import Connection, sql
from psycopg.types.json import Jsonb

from .collection.tables import DATASET_TABLES
from .research.documents import revoke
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
        for _, _, members in payload.get("resolved", []):
            if symbol in members:
                members.remove(symbol)
        payload.get("windows", {}).pop(symbol, None)
        payload.get("quote_members", {}).pop(symbol, None)
        payload.get("recovery_members", {}).pop(symbol, None)
        for markets in payload.get("retry", {}).get("scope", {}).values():
            for market, values in markets.items():
                markets[market] = [s for s in values if s != symbol]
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
                if isinstance(item, dict) and "requested_symbols" in item:
                    item["requested_symbols"] = [s for s in item["requested_symbols"] if s != symbol]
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
    for row in db.execute("""SELECT code,settings FROM collection_dataset
            WHERE settings #> '{collection,symbols}' ? %s FOR UPDATE""", (symbol,)):
        settings = row["settings"]
        selection = settings["collection"]
        selection["symbols"].remove(symbol)
        if selection["symbols"]:
            db.execute("UPDATE collection_dataset SET settings=%s,updated_at=now() WHERE code=%s",
                       (Jsonb(settings), row["code"]))
        else:
            db.execute("DELETE FROM collection_dataset WHERE code=%s", (row["code"],))


def purge_archive(db: Connection, symbol: str, archived_at: datetime) -> bool:
    """仅删除指定归档版本。版本失效返回 False，任务冲突抛 ArchiveBusy 并回滚。"""
    _lock_symbol(db, symbol)
    if not db.execute(
        """DELETE FROM watchlist_archive WHERE symbol=%s AND archived_at=%s
           AND NOT EXISTS (SELECT FROM watchlist_item WHERE symbol=%s)""",
        (symbol, archived_at, symbol),
    ).rowcount:
        return False
    # 活跃批次冻结了自选范围，不能在计算期间删除后又写回。
    batches = db.execute("""SELECT id,state,spec,result FROM work_run
        WHERE kind='score' AND spec->'symbols' ? %s FOR UPDATE""", (symbol,)).fetchall()
    for batch in batches:
        if batch["state"] in ("queued", "running"):
            raise ArchiveBusy
        batch["spec"]["symbols"].remove(symbol)
        if not batch["spec"]["symbols"]:
            db.execute("DELETE FROM work_run WHERE id=%s", (batch["id"],))
            continue
        result = batch["result"]
        if result:
            result["items"] = [r for r in result["items"] if r["symbol"] != symbol]
        db.execute("UPDATE work_run SET spec=%s,result=%s WHERE id=%s",
                   (Jsonb(batch["spec"]), Jsonb(result) if result else None, batch["id"]))
    db.execute("DELETE FROM composite_score WHERE symbol=%s", (symbol,))
    revoke(db, symbol)
    db.execute("DELETE FROM valuation_snapshot WHERE symbol=%s", (symbol,))
    db.execute("DELETE FROM security_quality_summary WHERE symbol=%s", (symbol,))
    _clean_legacy_scopes(db, symbol)
    dedicated = _clean_jobs(db, symbol)
    extra = [
        row["dataset"]
        for row in db.execute(
            "SELECT dataset FROM shared_dataset WHERE symbol=%s", (symbol,)
        )
    ]
    # 快照计划只共享行情和名录，不能让个人日线、交易状态随之永久保留。
    protected = {DATASET_TABLES[ds] for ds in extra}
    if extra:
        protected.add("security_master")
    if "日线" in extra:
        protected.update({"adjust_factor", "security_status", "technical_daily"})
        extra.extend(["复权因子", "复权因子:back_close_ratio", "复权因子:tushare_adj_factor", "交易状态", "交易状态:baostock"])
    # 业务表的删除触发器也写研究修订，必须最后清理修订，不能先删后留副本。
    # 关系视图不可写。仅清除未共享的该证券关系和对应退出历史。
    for dataset,kind in (("行业成员","industry"),("概念成员","concept")):
        if dataset not in extra:
            for relation in ("board_membership","board_membership_history"):
                db.execute(f"""DELETE FROM {relation} m USING board_master b
                    WHERE m.board_id=b.id AND b.board_type=%s AND m.symbol=%s""",(kind,symbol))
    for table in (*DATASET_TABLES.values(), "collection_cursor", "research_hit", "technical_score", "score_progress"):
        if table in ("public_ths_stock_industry","public_ths_stock_concepts","public_ths_directory"):
            continue
        if table in protected or ("日线" in extra and table in ("technical_score", "score_progress")):
            continue
        if extra and table == "collection_cursor":
            db.execute(
                sql.SQL("DELETE FROM {} WHERE symbol=%s AND dataset <> ALL(%s)").format(sql.Identifier(table)),
                (symbol, extra),
            )
            continue
        if table in TABLES:
            db.remove(table, symbol)
        else:
            db.execute(
                sql.SQL("DELETE FROM {} WHERE symbol=%s").format(sql.Identifier(table)),
                (symbol,),
            )
    db.execute("DELETE FROM input_version WHERE symbol=%s AND relation <> ALL(%s)",(symbol, sorted(protected)))
    db.execute("DELETE FROM quality_issue WHERE symbol=%s",(symbol,))
    db.execute("DELETE FROM input_receipt WHERE job_id=ANY(%s)",(list(dedicated),))
    db.execute("DELETE FROM research_revision WHERE symbol=%s", (symbol,))
    # 先释放业务表的 job_id 外键，再移除专属任务。
    if dedicated and extra:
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

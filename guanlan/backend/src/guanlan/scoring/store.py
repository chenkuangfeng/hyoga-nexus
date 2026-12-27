"""同版本串行推进，按股票分块读取、按批提交 UPSERT，严格限制行情截止日。"""

import json
import logging
from collections import defaultdict
from datetime import date, datetime

from psycopg import Connection
from psycopg.types.json import Jsonb

from ..market.windows import ZONE, cutoff
from .config import Rules
from .engine import step

log = logging.getLogger(__name__)


def version_row(db: Connection, version: str | None = None):
    """没有显式版本时使用唯一生效版本。"""
    return db.execute(
        "SELECT version,config FROM score_rule WHERE version=%s"
        if version
        else "SELECT version,config FROM score_rule WHERE active",
        (version,) if version else (),
    ).fetchone()


def _inputs(db, symbols, version, end, rebuild):
    # 每只股票独立起点。历史修订或指定更早的日期必须放弃后来的递推状态。
    saved = (
        db.execute(
            """
        SELECT p.symbol,p.day,p.state FROM score_progress p
        WHERE p.version=%s AND p.symbol=ANY(%s) AND p.day<=%s
        AND NOT EXISTS (SELECT FROM daily_bar b WHERE b.symbol=p.symbol AND b.day<=p.day AND b.fetched_at>p.checked_at)
        AND NOT EXISTS (SELECT FROM security_status s WHERE s.symbol=p.symbol AND s.business_date<=p.day AND s.updated_at>p.checked_at)
        AND NOT EXISTS (SELECT FROM trade_calendar c WHERE c.market=split_part(p.symbol,'.',1)
                         AND c.business_date<=p.day AND c.updated_at>p.checked_at)
    """,
            (version, symbols, end),
        ).fetchall()
        if not rebuild
        else []
    )
    states = {row["symbol"]: row for row in saved}
    start = [states.get(s, {}).get("day") for s in symbols]
    # 日历已覆盖时识别缺口；日历缺失时仅承认实际存在的交易记录。
    records = db.execute(
        """
      WITH scope AS (
        SELECT t.*,split_part(t.symbol,'.',1) AS market,
          (SELECT min(day) FROM daily_bar WHERE symbol=t.symbol AND day<=%(end)s) AS first
        FROM unnest(%(symbols)s::text[],%(start)s::date[]) t(symbol,prev)),
      dates AS (
        SELECT b.symbol,b.day FROM scope w JOIN daily_bar b USING(symbol)
          WHERE b.day<=%(end)s AND (w.prev IS NULL OR b.day>w.prev)
        UNION SELECT w.symbol,c.business_date FROM scope w JOIN trade_calendar c USING(market)
          WHERE c.is_open AND c.business_date BETWEEN w.first AND %(end)s AND (w.prev IS NULL OR c.business_date>w.prev)
        UNION SELECT w.symbol,s.business_date FROM scope w JOIN security_status s USING(symbol)
          WHERE s.suspended AND s.business_date BETWEEN w.first AND %(end)s AND (w.prev IS NULL OR s.business_date>w.prev))
      SELECT d.symbol,d.day,b.adjust,b.opening::float8,b.high::float8,b.low::float8,
             b.closing::float8,b.volume::float8,s.suspended
      FROM dates d LEFT JOIN daily_bar b USING(symbol,day)
      LEFT JOIN security_status s ON s.symbol=d.symbol AND s.business_date=d.day
      ORDER BY d.symbol,d.day
    """,
        {"symbols": symbols, "start": start, "end": end},
    )
    grouped = defaultdict(list)
    for row in records:
        grouped[row["symbol"]].append(row)
    return states, grouped


def _save(db, version, results, progress):
    """一次写入一批 JSON 记录。未改变的历史行不刷新时间。"""
    for offset in range(0, len(results), 500):
        db.execute(
            """
            INSERT INTO technical_score(symbol,version,day,total,result)
            SELECT symbol,%s,day,total,result FROM jsonb_to_recordset(%s)
            AS t(symbol text,day date,total float8,result jsonb)
            ON CONFLICT(symbol,version,day) DO UPDATE SET
                total=excluded.total,result=excluded.result,updated_at=now()
            WHERE technical_score.result IS DISTINCT FROM excluded.result
        """,
            (version, Jsonb(results[offset : offset + 500])),
        )
    if progress:
        db.execute(
            """
            INSERT INTO score_progress(symbol,version,day,state)
            SELECT symbol,%s,day,state FROM jsonb_to_recordset(%s)
            AS t(symbol text,day date,state jsonb)
            ON CONFLICT(symbol,version) DO UPDATE SET day=excluded.day,state=excluded.state,checked_at=now()
        """,
            (version, Jsonb(progress)),
        )


def calculate(
    db: Connection,
    version: str,
    rules: Rules,
    end: date,
    symbols: list[str] | None = None,
    rebuild: bool = False,
    automatic: bool = False,
) -> dict:
    """自选池批量增量或回放至 end，同版本互斥。单股无效输入不污染其他股票。"""
    if not db.execute(
        "SELECT pg_try_advisory_xact_lock(hashtext('guanlan.score'),hashtext(%s)) AS ok",
        (version,),
    ).fetchone()["ok"]:
        return {"busy": True}
    pool = (
        [
            r["symbol"]
            for r in db.execute(
                """
       SELECT w.symbol FROM watchlist_item w
       WHERE (%s::text[] IS NULL OR w.symbol=ANY(%s))
       ORDER BY w.symbol FOR SHARE
    """,
                (symbols, symbols),
            )
        ]
        if not automatic
        else []
    )
    if symbols and set(symbols) - set(pool):
        raise ValueError("outside_watchlist")
    if automatic:
        # 收盘任务仅处理首算、新日线或存在历史修订的标的。限制单次扫描，下一轮继续。
        pool = [
            r["symbol"]
            for r in db.execute(
                """
          SELECT w.symbol FROM watchlist_item w LEFT JOIN score_progress p ON p.symbol=w.symbol AND p.version=%s
          WHERE (
            EXISTS (SELECT FROM daily_bar b WHERE b.symbol=w.symbol AND b.day<=%s
              AND (p.day IS NULL OR b.day>p.day OR b.fetched_at>p.checked_at))
            OR EXISTS (SELECT FROM security_status s WHERE s.symbol=w.symbol AND s.business_date<=%s
              AND (s.business_date>p.day OR s.updated_at>p.checked_at) AND (s.suspended OR s.business_date<=p.day))
            OR EXISTS (SELECT FROM trade_calendar c WHERE c.market=w.market AND c.business_date<=%s
              AND (c.business_date>p.day OR c.updated_at>p.checked_at) AND (c.is_open OR c.business_date<=p.day)))
          ORDER BY p.checked_at NULLS FIRST,w.symbol LIMIT 25 FOR SHARE OF w SKIP LOCKED
        """,
                (version, end, end, end),
            )
        ]
    counts = {"processed": 0, "days": 0, "errors": [], "ruleVersion": version}
    for i in range(0, len(pool), 6):
        chunk = pool[i : i + 6]
        states, grouped = _inputs(db, chunk, version, end, rebuild)
        results, progress = [], []
        for symbol in chunk:
            bars = grouped[symbol]
            if not bars:
                continue
            state = states.get(symbol, {}).get("state", {})
            batch = []
            try:
                for bar in bars:
                    result = step(state, bar, rules)
                    batch.append(
                        {
                            "symbol": symbol,
                            "day": str(bar["day"]),
                            "total": result["totalScore"],
                            "result": result,
                        }
                    )
                # 在进入批量 SQL 之前隔离非有限值及序列化错误。
                json.dumps((batch, state), allow_nan=False)
            except Exception as exc:  # noqa: BLE001 -- 每只股票是独立的计算边界
                log.warning("评分失败 %s %s", symbol, type(exc).__name__)
                counts["errors"].append(symbol)
                continue
            results.extend(batch)
            progress.append({"symbol": symbol, "day": batch[-1]["day"], "state": state})
            counts["processed"] += 1
            counts["days"] += len(batch)
        _save(db, version, results, progress)
    return counts


def automatic_scores(db: Connection, now: datetime | None = None):
    """沿用上海时间 18 点日线截止口径，重启可补上上一个收盘窗口。"""
    current = now or datetime.now(ZONE)
    active = version_row(db)
    if active:
        return calculate(
            db,
            active["version"],
            Rules.model_validate(active["config"]),
            cutoff(current),
            automatic=True,
        )

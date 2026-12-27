"""同版本串行推进，按股票分块读取、按批提交 UPSERT，严格限制行情截止日。"""

import json
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta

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


def _changed_status(db, saved, end):
    """区分需要全量回放的历史修订和只需推进的新停牌日。"""
    if not saved:
        return {}
    symbols = [r["symbol"] for r in saved]
    return {
        r["symbol"]: r["revised"]
        for r in db.facts(
            "security_status",
            """WITH scope AS (SELECT unnest(?::VARCHAR[]) AS symbol,unnest(?::DATE[]) AS prev,
           unnest(?::TIMESTAMPTZ[]) AS checked)
        SELECT symbol,bool_or(business_date<=prev) AS revised
        FROM security_status JOIN scope USING(symbol)
        WHERE business_date<=? AND ((business_date<=prev AND updated_at>checked)
        OR (business_date>prev AND suspended)) GROUP BY symbol""",
            (symbols, [r["day"] for r in saved], [r["checked_at"] for r in saved], end),
            symbols=symbols,
            hi=end,
        )
    }


def _inputs(db, symbols, version, end, rebuild):
    # 每只股票独立起点。历史修订或指定更早的日期必须放弃后来的递推状态。
    saved = (
        db.execute(
            """
        SELECT p.symbol,p.day,p.state,p.checked_at FROM score_progress p
        WHERE p.version=%s AND p.symbol=ANY(%s) AND p.day<=%s
        AND NOT EXISTS (SELECT FROM trade_calendar c WHERE c.market=split_part(p.symbol,'.',1)
                         AND c.business_date<=p.day AND c.updated_at>p.checked_at)
    """,
            (version, symbols, end),
        ).fetchall()
        if not rebuild
        else []
    )
    changed = _changed_status(db, saved, end)
    states = {row["symbol"]: row for row in saved if not changed.get(row["symbol"])}
    # 只把当前批次的状态边界传入 DuckDB，历史行情不经 PostgreSQL。
    records = db.facts(
        "daily_bar",
        """WITH scope AS (
      SELECT unnest(?::VARCHAR[]) AS symbol,unnest(?::DATE[]) AS prev,unnest(?::TIMESTAMPTZ[]) AS checked),
      bars AS (SELECT b.*,w.prev,min(b.day) OVER (PARTITION BY b.symbol) AS first_day,
        bool_or(b.day<=w.prev AND b.fetched_at>w.checked) OVER (PARTITION BY b.symbol) AS revised
        FROM daily_bar b JOIN scope w USING(symbol) WHERE b.day<=?)
      SELECT symbol,day,first_day,revised,adjust,opening::DOUBLE AS opening,high::DOUBLE AS high,
        low::DOUBLE AS low,closing::DOUBLE AS closing,volume::DOUBLE AS volume
      FROM bars WHERE prev IS NULL OR revised OR day>prev OR day=first_day""",
        (
            symbols,
            [states.get(s, {}).get("day") for s in symbols],
            [states.get(s, {}).get("checked_at") for s in symbols],
            end,
        ),
        symbols=symbols,
        hi=end,
    )
    bars = defaultdict(dict)
    for r in records:
        if r["revised"]:
            states.pop(r["symbol"], None)
        bars[r["symbol"]][r["day"]] = r
    grouped = defaultdict(list)
    for symbol, history in bars.items():
        start = min(history)
        if symbol in states:
            start = max(start, states[symbol]["day"] + timedelta(days=1))
        if start > end:
            continue
        dates = {day for day in history if day >= start}
        dates.update(
            r["business_date"]
            for r in db.execute(
                """SELECT business_date FROM trade_calendar
          WHERE market=%s AND is_open AND business_date BETWEEN %s AND %s""",
                (symbol.split(".")[0], start, end),
            )
        )
        status = {
            r["business_date"]: r["suspended"]
            for r in db.facts(
                "security_status",
                """SELECT business_date,suspended FROM security_status
          WHERE symbol=%s AND business_date BETWEEN %s AND %s""",
                (symbol, start, end),
                symbols=[symbol],
                lo=start,
                hi=end,
            )
        }
        dates.update(d for d, suspended in status.items() if suspended)
        grouped[symbol] = [
            {
                **history.get(d, {}),
                "symbol": symbol,
                "day": d,
                "suspended": status.get(d),
            }
            for d in sorted(dates)
        ]
    return states, grouped


def _save(db, version, results, progress):
    """一次写入一批 JSON 记录。未改变的历史行不刷新时间。"""
    for offset in range(0, len(results), 500):
        db.merge(
            "technical_score",
            [dict(r, version=version) for r in results[offset : offset + 500]],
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
        watched = [r["symbol"] for r in db.execute("SELECT symbol FROM watchlist_item")]
        saved = db.execute(
            "SELECT symbol,day,checked_at FROM score_progress WHERE version=%s AND symbol=ANY(%s)",
            (version, watched),
        ).fetchall()
        changed = _changed_status(db, saved, end)
        updated = db.facts(
            "daily_bar",
            """SELECT symbol,max(day) AS latest,max(fetched_at) AS modified
             FROM daily_bar WHERE symbol=ANY(?) AND day<=? GROUP BY symbol""",
            (watched, end),
            symbols=watched,
            hi=end,
        )
        pool = [
            r["symbol"]
            for r in db.execute(
                """
          SELECT w.symbol FROM watchlist_item w LEFT JOIN score_progress p ON p.symbol=w.symbol AND p.version=%s
          LEFT JOIN unnest(%s::text[],%s::date[],%s::timestamptz[]) b(symbol,latest,modified) ON b.symbol=w.symbol
          WHERE (
            (b.latest IS NOT NULL AND (p.day IS NULL OR b.latest>p.day OR b.modified>p.checked_at))
            OR w.symbol=ANY(%s)
            OR EXISTS (SELECT FROM trade_calendar c WHERE c.market=w.market AND c.business_date<=%s
              AND (c.business_date>p.day OR c.updated_at>p.checked_at) AND (c.is_open OR c.business_date<=p.day)))
          ORDER BY p.checked_at NULLS FIRST,w.symbol LIMIT 25 FOR SHARE OF w SKIP LOCKED
        """,
                (
                    version,
                    [r["symbol"] for r in updated],
                    [r["latest"] for r in updated],
                    [r["modified"] for r in updated],
                    list(changed),
                    end,
                ),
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

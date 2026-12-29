"""共享指标写入串行推进，按股票分块读取、按批提交 UPSERT，严格限制行情截止日。"""

import json
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta

from psycopg import Connection
from psycopg.types.json import Jsonb

from ..market.windows import ZONE, cutoff
from .config import Params, Rules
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
      SELECT symbol,day,job_id,first_day,revised,adjust,opening::DOUBLE AS opening,high::DOUBLE AS high,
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


def _point(symbol, bar, values):
    """复用技术指标业务键，来源任务追溯到当日日线。"""
    from ..collection.engine import normalize

    market = symbol.split(".")[0]
    key, day, _, body = normalize(
        "技术指标",
        market,
        {
            "security_id": symbol,
            "trade_date": str(bar["day"]),
            **values,
        },
    )
    return dict(
        body,
        symbol=symbol,
        market=market,
        business_date=day,
        provider="local",
        job_id=bar["job_id"],
        identity_key=key,
    )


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


def _automatic_pool(db, version, end):
    """用分区清单缩小候选范围，仅打开候选文件核实截止日前的变更。"""
    pending = list(db.pending_symbols("daily_bar", "security_status"))
    candidates = db.execute(
        """WITH scope AS (
          SELECT symbol FROM watchlist_item
          UNION SELECT symbol FROM shared_dataset WHERE dataset='日线'
        )
        SELECT w.symbol,p.day,p.checked_at FROM scope w
        LEFT JOIN score_progress p ON p.symbol=w.symbol AND p.version=%s
        WHERE w.symbol=ANY(%s) OR EXISTS (
          SELECT FROM parquet_file f WHERE f.symbol=w.symbol AND f.dataset='daily_bar'
          AND f.period<=%s AND (p.day IS NULL OR f.latest>p.day OR f.modified>p.checked_at))
        OR (p.day IS NOT NULL AND (
          EXISTS (SELECT FROM parquet_file f WHERE f.symbol=w.symbol AND f.dataset='security_status'
             AND f.period<=%s AND (f.latest>p.day OR f.modified>p.checked_at))
          OR EXISTS (SELECT FROM trade_calendar c WHERE c.market=split_part(w.symbol,'.',1)
             AND c.business_date<=%s AND (c.business_date>p.day OR c.updated_at>p.checked_at)
             AND (c.is_open OR c.business_date<=p.day))))
        ORDER BY p.checked_at NULLS FIRST,w.symbol""",
        (version, pending, end, end, end),
    ).fetchall()
    pool = []
    for offset in range(0, len(candidates), 25):
        chunk = candidates[offset : offset + 25]
        symbols = [r["symbol"] for r in chunk]
        # 文件最大日期可能晚于截止日，不能让这些证券长期占用批次名额。
        changed = _changed_status(db, [r for r in chunk if r["day"]], end)
        updated = db.facts(
            "daily_bar",
            """SELECT symbol,max(day) AS latest,max(fetched_at) AS modified
             FROM daily_bar WHERE symbol=ANY(?) AND day<=? GROUP BY symbol""",
            (symbols, end),
            symbols=symbols,
            hi=end,
        )
        eligible = db.execute(
            """SELECT b.symbol FROM unnest(%s::text[],%s::date[],%s::timestamptz[]) b(symbol,latest,modified)
               LEFT JOIN score_progress p ON p.symbol=b.symbol AND p.version=%s
               WHERE p.day IS NULL OR b.latest>p.day OR b.modified>p.checked_at OR b.symbol=ANY(%s)
                  OR EXISTS (SELECT FROM trade_calendar c WHERE c.market=split_part(b.symbol,'.',1)
                    AND c.business_date<=%s AND (c.business_date>p.day OR c.updated_at>p.checked_at)
                    AND (c.is_open OR c.business_date<=p.day))""",
            (
                [r["symbol"] for r in updated],
                [r["latest"] for r in updated],
                [r["modified"] for r in updated],
                version,
                list(changed),
                end,
            ),
        )
        selected = {r["symbol"] for r in eligible}
        pool.extend(s for s in symbols if s in selected)
        if len(pool) >= 25:
            break
    # 个人清理和移出自选期间不写回已失去授权的证券。
    locked = {
        r["symbol"]
        for r in db.execute(
            "SELECT symbol FROM watchlist_item WHERE symbol=ANY(%s) FOR SHARE SKIP LOCKED",
            (pool[:25],),
        )
    }
    locked.update(
        r["symbol"]
        for r in db.execute(
            "SELECT symbol FROM shared_dataset WHERE dataset='日线' AND symbol=ANY(%s)",
            (pool[:25],),
        )
    )
    return [s for s in pool[:25] if s in locked]


def calculate(
    db: Connection,
    version: str,
    rules: Rules,
    end: date,
    symbols: list[str] | None = None,
    rebuild: bool = False,
    automatic: bool = False,
    technical_counts: dict | None = None,
    authorized: set[str] | None = None,
) -> dict:
    """手动限自选，自动包含共享日线，各版本共享技术指标写锁。可选 technical_counts 接收实际指标行数。"""
    if not db.execute(
        "SELECT pg_try_advisory_xact_lock(hashtext('guanlan.score'),hashtext('technical_daily')) AS ok"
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
    # 计划执行器已核对配置快照，授权仅覆盖当前技术指标切片。
    if authorized is not None and symbols and not automatic:
        pool = sorted(set(symbols) & authorized)
    if symbols and set(symbols) - set(pool):
        raise ValueError("outside_watchlist")
    if automatic:
        pool = _automatic_pool(db, version, end)
    standard = Params()
    if all(
        getattr(rules, name) == getattr(standard, name) for name in Params.model_fields
    ):
        standard = None
    counts = {"processed": 0, "days": 0, "errors": [], "ruleVersion": version}
    for i in range(0, len(pool), 6):
        chunk = pool[i : i + 6]
        states, grouped = _inputs(db, chunk, version, end, rebuild)
        results, progress, points = [], [], []
        for symbol in chunk:
            bars = grouped[symbol]
            if not bars:
                continue
            state = states.get(symbol, {}).get("state", {})
            batch, technical = [], []
            try:
                for bar in bars:
                    values = {}
                    result = step(state, bar, rules, standard=standard, output=values)
                    if values:
                        technical.append(_point(symbol, bar, values))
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
            if symbol not in states:
                # 历史修订可能让旧指标失效。仅替换本次回放范围，保留截止日以后的数据。
                db.remove("technical_daily", symbol, through=end)
            points.extend(technical)
            results.extend(batch)
            progress.append({"symbol": symbol, "day": batch[-1]["day"], "state": state})
            counts["processed"] += 1
            counts["days"] += len(batch)
        written = db.merge("technical_daily", points, replace=True)
        if technical_counts is not None:
            technical_counts["received"] += len(points)
            technical_counts["written"] += written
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

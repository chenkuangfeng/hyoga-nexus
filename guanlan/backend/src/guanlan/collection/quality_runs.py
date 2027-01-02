"""单快照检查与原子发布。进度用独立事务，失败保留上次成功报告及变更标记。"""

import logging
from datetime import timedelta

from fastapi import HTTPException, Query
from psycopg.types.json import Jsonb

from ..market.windows import ZONE
from . import quality, source_snapshot
from .monitor import report

RULES = "inputs-3"


class Cancelled(Exception):
    """用户请求取消或范围变更。"""


def issues(run, code, row):
    """连续自然日上同一异常合并为一个区间，缺日线不重复派生多个修复项。"""
    spans = {}
    for entry in reversed(row["matrix"]):
        day = entry["day"]
        fields = entry.get("fields", {})
        if entry["status"] == "日历未知":
            fields = {"日历": "待核实"}
        for field, state in fields.items():
            if state in ("齐全", "预热中", "缺日线"):
                continue
            key = (field, state)
            span = spans.get(key)
            if span and span[4] + timedelta(days=1) == day:
                span[4] = day
                span[5] += 1
            else:
                if span:
                    yield span
                spans[key] = [run, code, field, day, day, 1, state]
    yield from spans.values()


def execute(cfg, incremental):
    """会话锁防止重复运行，进程退出后的悬挂记录在下次获得锁时关闭。"""
    with cfg.db() as guard:
        if not guard.execute(
            "SELECT pg_try_advisory_lock(7323,hashtext(current_schema())) AS ok"
        ).fetchone()["ok"]:
            return None
        guard.execute("""UPDATE quality_run SET state='failed',error='上次运行中断',finished_at=now()
                         WHERE state='running'""")
        run = guard.execute(
            """INSERT INTO quality_run(mode,rule_version) VALUES(%s,%s) RETURNING id""",
            ("incremental" if incremental else "full", RULES),
        ).fetchone()["id"]
        guard.execute("INSERT INTO quality_progress(run_id) VALUES(%s)", (run,))
        guard.commit()
        try:
            with cfg.db() as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                _publish(db, guard, run, incremental)
        except Exception as exc:
            guard.rollback()
            cancelled = (
                isinstance(exc, Cancelled)
                or guard.execute(
                    "SELECT cancelled FROM quality_run WHERE id=%s", (run,)
                ).fetchone()["cancelled"]
            )
            error = (
                "用户取消"
                if cancelled
                else (
                    str(exc)
                    if str(exc).startswith("来源核查失败 · ")
                    else "核查失败，请检查日志"
                )
            )
            guard.execute(
                "UPDATE quality_run SET state=%s,error=%s,finished_at=now() WHERE id=%s",
                ("cancelled" if cancelled else "failed", error, run),
            )
            if not cancelled:
                logging.getLogger(__name__).exception("质量检查失败 #%s", run)
        return run


def _publish(db, guard, run, incremental):
    """并发采集提交的新标记对本事务不可见，留给下一轮，不靠时钟猜测变更。"""
    scope = quality.scope_for(db)
    key = scope["key"] if scope else None
    codes = scope["symbols"] if scope else set()
    prior = db.execute(
        """SELECT id,scope,rule_version FROM quality_run WHERE state='done' ORDER BY id DESC LIMIT 1"""
    ).fetchone()
    previous = (
        prior["id"]
        if prior and prior["scope"] == key and prior["rule_version"] == RULES
        else None
    )
    changes = {
        r["symbol"] for r in db.execute("DELETE FROM input_delta RETURNING symbol")
    }
    reuse = bool(incremental and previous and "" not in changes)
    if reuse:
        existing = {
            r["symbol"]
            for r in db.execute(
                "SELECT symbol FROM security_quality_summary WHERE scope=%s", (key,)
            )
        }
        dirty = sorted((codes & changes) | (codes - existing))
        db.execute(
            """INSERT INTO quality_issue SELECT %s,symbol,field,first_day,last_day,count,state
                    FROM quality_issue WHERE run_id=%s AND symbol<>ALL(%s)""",
            (run, previous, dirty),
        )
    else:
        dirty = sorted(codes)

    def progress(done=0):
        guard.execute(
            """UPDATE quality_progress SET processed=%s,total=%s,heartbeat=clock_timestamp()
                         WHERE run_id=%s""",
            (done, len(dirty), run),
        )
        stop = guard.execute(
            "SELECT cancelled FROM quality_run WHERE id=%s", (run,)
        ).fetchone()["cancelled"]
        guard.commit()
        if stop:
            raise Cancelled

    sources = source_snapshot.scan(db, progress)
    start = db.execute("SELECT now() AS t").fetchone()["t"]
    db.execute(
        "DELETE FROM security_quality_summary WHERE scope IS DISTINCT FROM %s", (key,)
    )
    for offset in range(0, len(dirty), 32):
        progress(offset)
        data = quality.inspect(db, scope, dirty[offset : offset + 32], True)
        with db.cursor() as cur:
            cur.executemany(
                """INSERT INTO security_quality_summary VALUES (%s,%s,%s,%s)
                ON CONFLICT (symbol) DO UPDATE SET scope=excluded.scope,checked_at=excluded.checked_at,
                metrics=excluded.metrics""",
                [
                    (s, key, start, Jsonb(quality.compact(row)))
                    for s, row in data.items()
                ],
            )
            cur.executemany(
                "INSERT INTO quality_issue VALUES(%s,%s,%s,%s,%s,%s,%s)",
                (span for s, row in data.items() for span in issues(run, s, row)),
            )
    summary = quality.aggregate(quality.cached(db, scope))
    if summary["checked"] != len(codes):
        raise RuntimeError("incomplete")
    summary.pop("timeline")
    if scope:
        summary["sizes"] = {r["dataset"]: r["bytes"] for r in report(db)}
        db.execute(
            """INSERT INTO dataset_quality_summary VALUES(%s,%s,%s,%s)
            ON CONFLICT(day) DO UPDATE SET scope=excluded.scope,checked_at=excluded.checked_at,metrics=excluded.metrics""",
            (start.astimezone(ZONE).date(), key, start, Jsonb(summary)),
        )
    stats = db.execute(
        """WITH old AS (SELECT symbol,field,state FROM quality_issue WHERE run_id=%s GROUP BY 1,2,3),
           present AS (SELECT symbol,field,state FROM quality_issue WHERE run_id=%s GROUP BY 1,2,3)
           SELECT count(present.symbol) AS problems,count(*) FILTER(WHERE old.symbol IS NULL) AS added,
                  count(*) FILTER(WHERE present.symbol IS NULL) AS resolved
           FROM old FULL JOIN present USING(symbol,field,state)""",
        (previous, run),
    ).fetchone()
    if not previous:
        stats.update(added=None, resolved=None)
    summary.update(
        stats,
        reused=len(codes) - len(dirty),
        previous=previous,
        invalid=sum(r["invalid"] for rows in sources.values() for r in rows),
        progress_issues=sum(bool(r.get("boundary_mismatch") or r.get("calendar_gaps"))
                            for rows in sources.values() for r in rows),
        sources=len(sources),
    )
    progress(len(dirty))
    db.execute(
        """UPDATE quality_run SET state='done',finished_at=clock_timestamp(),scope=%s,
       total=%s,processed=%s,report=%s WHERE id=%s""",
        (key, len(codes), len(dirty), Jsonb(summary), run),
    )


def register(app, authenticated):
    """历史报告、异常定位与取消只能由已登录用户访问。"""

    @app.get("/api/v1/monitor/runs")
    def runs(db=authenticated):
        return db.execute("""SELECT r.id,r.mode,r.state,r.started_at,r.finished_at,r.error,r.rule_version,
           p.processed,p.total,p.heartbeat,r.report,r.cancelled,
           EXISTS(SELECT FROM input_delta) AS changed FROM quality_run r
           JOIN quality_progress p ON p.run_id=r.id ORDER BY r.id DESC LIMIT 30""").fetchall()

    @app.get("/api/v1/monitor/runs/{run}/issues")
    def details(
        run: int,
        page: int = Query(1, ge=1),
        symbol: str = "",
        field: str = "",
        db=authenticated,
    ):
        args = (run, symbol, symbol, field, field)
        where = " FROM quality_issue WHERE run_id=%s AND (%s='' OR symbol=%s) AND (%s='' OR field=%s)"
        return {
            "total": db.execute("SELECT count(*) n" + where, args).fetchone()["n"],
            "rows": db.execute(
                "SELECT *"
                + where
                + " ORDER BY symbol,field,first_day,state LIMIT 50 OFFSET %s",
                (*args, (page - 1) * 50),
            ).fetchall(),
        }

    @app.post("/api/v1/monitor/runs/{run}/cancel")
    def cancel(run: int, db=authenticated):
        if not db.execute(
            "UPDATE quality_run SET cancelled=true WHERE id=%s AND state='running'",
            (run,),
        ).rowcount:
            raise HTTPException(409, "not_active")
        return {"accepted": True}

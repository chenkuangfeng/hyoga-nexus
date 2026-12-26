"""清单授权的日线任务。网络请求期间不占用事务，提交前重新核对资格。"""

from datetime import datetime
from time import sleep

import httpx
from psycopg import Connection
from psycopg.types.json import Jsonb

from . import market, service
from .config import Settings


def enqueue(db: Connection, key: str) -> int | None:
    """仅允许一个同步任务，同一请求键重放原 ID，其他并发请求返回忙。"""
    existing = db.execute("SELECT id FROM job WHERE request_key=%s", (key,)).fetchone()
    if existing:
        return existing["id"]
    payload = service.preview(db.execute("SELECT mode,symbols FROM pool").fetchall())
    if not payload:
        return None
    row = db.execute(
        """INSERT INTO job(request_key,payload,kind) VALUES(%s,%s,'daily')
                       ON CONFLICT DO NOTHING RETURNING id""",
        (key, Jsonb(payload)),
    ).fetchone()
    if row:
        service.audit(db, "daily_submitted")
    else:
        row = db.execute("SELECT id FROM job WHERE request_key=%s", (key,)).fetchone()
    return row["id"] if row else None


def eligible(db: Connection, symbol: str, years: int) -> bool:
    """退池后失效，精养降级禁止继续长窗补采。"""
    return bool(
        db.execute(
            """SELECT id FROM pool WHERE symbols ? %s
                 AND (mode='deep' OR %s=3) FOR SHARE""",
            (symbol, years),
        ).fetchall()
    )


def heartbeat(db: Connection, task: dict, progress: int) -> bool:
    return bool(
        db.execute(
            """UPDATE job SET progress=%s,lease_until=clock_timestamp()+interval '30 seconds'
      WHERE id=%s AND state='running' AND generation=%s AND lease_until>clock_timestamp()""",
            (progress, task["id"], task["generation"]),
        ).rowcount
    )


def run(settings: Settings, task: dict) -> None:
    """逐片保存并报告每只股票的行数和错误码，已提交页在接管后可复用。"""
    to = market.cutoff(datetime.now(market.ZONE))
    results = []
    with httpx.Client(timeout=8, follow_redirects=False) as client:
        for i, item in enumerate(task["payload"]):
            symbol = item["symbol"]
            years = item["years"]
            progress = 10 + int(85 * i / len(task["payload"]))
            result = {**item, "written": 0, "error": None}
            results.append(result)
            with settings.db() as db:
                if not heartbeat(db, task, progress):
                    return
                bounds = (
                    db.execute(
                        """SELECT requested_from,(SELECT max(day) FROM daily_bar WHERE symbol=%s) latest
                           FROM daily_source WHERE symbol=%s""",
                        (symbol, symbol),
                    ).fetchone()
                    or {}
                )
            start = market.start_date(to, years)
            for lo, hi in market.windows(
                start, to, bounds.get("requested_from"), bounds.get("latest")
            ):
                with settings.db() as db:
                    if not heartbeat(db, task, progress):
                        return
                    if not eligible(db, symbol, years):
                        result["error"] = "scope_changed"
                        break
                try:
                    sleep(0.3)
                    page = market.fetch(client, symbol, lo, hi)
                except market.SourceError as exc:
                    result["error"] = str(exc)
                    break
                with settings.db() as db:
                    if not heartbeat(db, task, progress):
                        return
                    if not eligible(db, symbol, years):
                        result["error"] = "scope_changed"
                        break
                    result["written"] += market.save(db, task["id"], symbol, lo, page)
            if result["error"] == "rate_limited":
                results.extend(
                    {**s, "written": 0, "error": "rate_limited"}
                    for s in task["payload"][i + 1 :]
                )
                break
    failed = sum(bool(r["error"]) for r in results)
    state = (
        "succeeded"
        if not failed
        else "partial"
        if failed < len(results) or any(r["written"] for r in results)
        else "failed"
    )
    with settings.db() as db:
        if heartbeat(db, task, 100):
            db.execute(
                "UPDATE job SET state=%s,result=%s,lease_until=NULL WHERE id=%s",
                (state, Jsonb(results), task["id"]),
            )
            service.audit(db, "daily_" + state)

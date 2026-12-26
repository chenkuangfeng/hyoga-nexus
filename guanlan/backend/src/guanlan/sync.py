"""清单授权的日线任务。网络请求期间不占用事务，提交前重新核对资格。"""

from datetime import datetime
from functools import partial

import httpx
from psycopg import Connection
from psycopg.types.json import Jsonb

from . import market, service
from .config import Settings


def enqueue(
    db: Connection,
    key: str,
    *,
    schedule_code: str = "daily_sync",
    trigger_type: str = "manual",
) -> int | None:
    """仅允许一个同步任务，同一请求键重放原 ID，其他并发请求返回忙。"""
    existing = db.execute("SELECT id FROM job WHERE request_key=%s", (key,)).fetchone()
    if existing:
        return existing["id"]
    payload = service.preview(service.task_inputs(db, schedule_code))
    if not payload:
        return None
    row = db.execute(
        """INSERT INTO job(request_key,payload,kind,schedule_code,trigger_type)
           VALUES(%s,%s,'daily',%s,%s)
           ON CONFLICT DO NOTHING RETURNING id""",
        (key, Jsonb(payload), schedule_code, trigger_type),
    ).fetchone()
    if row:
        service.audit(db, "daily_submitted")
    else:
        row = db.execute("SELECT id FROM job WHERE request_key=%s", (key,)).fetchone()
    return row["id"] if row else None


def eligible(db: Connection, symbol: str, years: int) -> bool:
    """每次重新核对当前授权，缩短窗口或撤销代码后旧任务不得继续。"""
    row = db.execute(
        "SELECT schedule_config->'scope' AS scope FROM schedule_task WHERE code='daily_sync' FOR SHARE"
    ).fetchone()
    if not row:
        return False
    if row["scope"] is not None:
        return years <= row["scope"]["years"] and symbol in row["scope"]["symbols"]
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


class LeaseLost(Exception):
    """任务被取消或由其他执行者接管，旧执行者立即退出。"""


def authorize(
    settings: Settings, task: dict, progress: int, symbol: str, years: int
) -> None:
    """每次请求前单独提交续租，网络等待期间不持有数据库事务。"""
    with settings.db() as db:
        if not heartbeat(db, task, progress):
            raise LeaseLost
        if not eligible(db, symbol, years):
            raise market.SourceError("scope_changed")


def run(settings: Settings, task: dict) -> None:
    """逐片保存并报告每只股票的行数和错误码，已提交页在接管后可复用。"""
    to = market.cutoff(datetime.now(market.ZONE))

    # 同一时间只有一个日线任务。任务重试或再次手动启动也必须尊重冷却。
    def cool_down(vendor: str, seconds: float) -> None:
        with settings.db() as db:
            db.execute(
                """INSERT INTO source_cooldown(vendor,retry_at)
                VALUES (%s, now() + make_interval(secs => %s))
                ON CONFLICT(vendor) DO UPDATE SET retry_at =
                greatest(source_cooldown.retry_at, excluded.retry_at)""",
                (vendor, seconds),
            )

    with settings.db() as db:
        config = db.execute(
            "SELECT schedule_config FROM schedule_task WHERE code='daily_sync'"
        ).fetchone()["schedule_config"]
        blocked = {
            row["vendor"]
            for row in db.execute(
                "SELECT vendor FROM source_cooldown WHERE retry_at > now()"
            )
        }
    router = market.DailyRouter(
        requests_per_minute=config.get("requests_per_minute", 60),
        blocked=blocked,
        on_limit=cool_down,
    )
    results = []
    with httpx.Client(timeout=8, follow_redirects=False) as client:
        for i, item in enumerate(task["payload"]):
            symbol = item["symbol"]
            years = item["years"]
            progress = 10 + int(85 * i / len(task["payload"]))
            result = {**item, "written": 0, "error": None, "attempts": []}
            check = partial(authorize, settings, task, progress, symbol, years)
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
                try:
                    page = router.fetch(
                        client, symbol, lo, hi, check, result["attempts"]
                    )
                except LeaseLost:
                    return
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
                "UPDATE job SET state=%s,result=%s,lease_until=NULL,finished_at=now() WHERE id=%s",
                (state, Jsonb(results), task["id"]),
            )
            service.audit(db, "daily_" + state)

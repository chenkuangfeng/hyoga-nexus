"""PostgreSQL 队列。由统一计划任务表驱动定时调度。"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from psycopg import Connection
from psycopg.types.json import Jsonb

from . import schedules
from .collection import engine
from .config import Settings


def run_schedule_now(db: Connection, code: str, idempotency_key: str) -> int | None:
    """按计划任务编码立即手动触发一次执行；任务不存在返回 None，空清单或忙碌抛 ValueError。"""
    row = db.execute(
        "SELECT code,kind FROM schedule_task WHERE code=%s FOR UPDATE", (code,)
    ).fetchone()
    if not row:
        return None
    if row["kind"] == "collection":
        job_id = engine.enqueue(
            db, code, f"collection:{code}:manual:{idempotency_key}", "manual"
        )
        if not job_id:
            raise ValueError("busy_or_empty")
        db.execute("UPDATE schedule_task SET last_run_at=now() WHERE code=%s", (code,))
        return job_id
    return None


def schedule(db: Connection, now: datetime | None = None) -> None:
    """扫描已启用且到期的计划任务并派发执行；空范围不派发。"""
    current = (
        datetime.now(UTC)
        if now is None
        else (now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC))
    )
    due_rows = db.execute(
        """SELECT code,kind,schedule_type,schedule_config,timezone,next_run_at
           FROM schedule_task
           WHERE enabled = true AND next_run_at IS NOT NULL AND next_run_at <= %s
           FOR UPDATE SKIP LOCKED""",
        (current,),
    ).fetchall()

    for row in due_rows:
        tz_name = row["timezone"] or schedules.DEFAULT_TIMEZONE
        slot_local = row["next_run_at"].astimezone(ZoneInfo(tz_name))
        slot_stamp = slot_local.strftime("%Y%m%d%H%M")
        if row["kind"] == "collection":
            engine.enqueue(
                db,
                row["code"],
                f"collection:{row['code']}:auto:{slot_stamp}",
                "scheduled",
            )
        next_at = schedules.next_runs(
            row["schedule_type"],
            row["schedule_config"],
            after=current,
            count=1,
            tz_name=tz_name,
        )[0]
        db.execute(
            """UPDATE schedule_task
               SET last_run_at=%s, next_run_at=%s, updated_at=now()
               WHERE code=%s""",
            (current, next_at, row["code"]),
        )


def claim(db: Connection) -> dict | None:
    """并发跳过锁定行。过期任务最多尝试三次，每次领取递增代次。"""
    db.execute("""UPDATE job SET state='failed',error='lease_exhausted',lease_until=NULL,finished_at=now()
        WHERE state='running' AND generation>=3 AND lease_until<=now()""")
    # 只串行化领取，不占用任务执行期。其他任务仍能绕过已到并发上限的研究队列。
    may_claim_research = db.execute(
        "SELECT pg_try_advisory_xact_lock(hashtext(current_schema()), 12004) AS acquired"
    ).fetchone()["acquired"]
    return db.execute("""UPDATE job SET state='running',generation=generation+1,
        lease_until=now()+interval '30 seconds',progress=10
        WHERE id=(SELECT id FROM job WHERE (state='queued' OR
        (state='running' AND lease_until<=now() AND generation<3))
        AND (NOT (payload ? 'research') OR (%s AND
             (SELECT count(*) FROM job WHERE state='running' AND lease_until>now()
              AND payload ? 'research') < 4))
        ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING id,generation,payload,kind,schedule_code""", (may_claim_research,)).fetchone()


def publish(
    db: Connection,
    task: dict,
    progress: int,
    result: list | None = None,
    error: str | None = None,
) -> bool:
    """更新心跳或提交终态；失效、取消或被接管的执行者不得写回。"""
    state = "failed" if error else "succeeded" if result is not None else "running"
    return bool(
        db.execute(
            """UPDATE job SET progress=%s,state=%s,result=%s,error=%s,
      lease_until=CASE WHEN %s='running' THEN clock_timestamp()+interval '30 seconds' END,
      finished_at=CASE WHEN %s='running' THEN finished_at ELSE clock_timestamp() END
      WHERE id=%s AND generation=%s AND state='running' AND lease_until>clock_timestamp()""",
            (
                progress,
                state,
                Jsonb(result) if result is not None else None,
                error,
                state,
                state,
                task["id"],
                task["generation"],
            ),
        ).rowcount
    )


def run_one(settings: Settings) -> bool:
    """单次处理一个任务，提交与领取不共用长事务。"""
    with settings.db() as db:
        task = claim(db)
    if not task:
        return False
    engine.run(settings, task)
    return True

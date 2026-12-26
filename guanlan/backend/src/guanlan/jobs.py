"""PostgreSQL 队列。本地计划与联网日线分开派发，由统一计划任务表驱动定时调度。"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from psycopg import Connection
from psycopg.types.json import Jsonb

from . import schedules, sync
from .collection import engine
from .config import Settings
from .service import audit, preview, task_inputs


def submit(
    db: Connection,
    key: str,
    *,
    schedule_code: str = "plan_preview",
    trigger_type: str = "manual",
) -> int:
    """同键返回原任务，首次提交时冻结清单。调度和手动请求分命名空间。"""
    payload = task_inputs(db, schedule_code)
    row = db.execute(
        """INSERT INTO job(request_key,payload,schedule_code,trigger_type)
           VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
        (key, Jsonb(payload), schedule_code, trigger_type),
    ).fetchone()
    if row:
        audit(db, "plan_submitted")
        return row["id"]
    return db.execute("SELECT id FROM job WHERE request_key=%s", (key,)).fetchone()[
        "id"
    ]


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
    if not task_inputs(db, code):
        raise ValueError("busy_or_empty")

    if row["kind"] == "daily":
        job_id = sync.enqueue(
            db,
            f"sync:manual:{idempotency_key}",
            schedule_code=code,
            trigger_type="manual",
        )
        if not job_id:
            raise ValueError("busy_or_empty")
    else:
        job_id = submit(
            db,
            f"manual:{code}:{idempotency_key}",
            schedule_code=code,
            trigger_type="manual",
        )

    db.execute(
        "UPDATE schedule_task SET last_run_at=now(), updated_at=now() WHERE code=%s",
        (code,),
    )
    return job_id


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
        if row["kind"] != "collection" and not task_inputs(db, row["code"]):
            continue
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
        elif row["kind"] == "daily":
            sync.enqueue(
                db,
                f"sync:auto:{slot_stamp}",
                schedule_code=row["code"],
                trigger_type="scheduled",
            )
        else:
            submit(
                db,
                f"daily:{slot_stamp}",
                schedule_code=row["code"],
                trigger_type="scheduled",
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
    return db.execute("""UPDATE job SET state='running',generation=generation+1,
        lease_until=now()+interval '30 seconds',progress=10
        WHERE id=(SELECT id FROM job WHERE state='queued' OR
        (state='running' AND lease_until<=now() AND generation<3)
        ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING id,generation,payload,kind,schedule_code""").fetchone()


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
    if task["kind"] == "collection":
        engine.run(settings, task)
        return True
    if task["kind"] == "daily":
        sync.run(settings, task)
        return True
    with settings.db() as db:
        if not publish(db, task, 50):
            return True
    try:
        result = preview(task["payload"])
    except (TypeError, KeyError):
        with settings.db() as db:
            publish(db, task, 50, error="invalid_snapshot")
    else:
        with settings.db() as db:
            publish(db, task, 100, result=result)
    return True

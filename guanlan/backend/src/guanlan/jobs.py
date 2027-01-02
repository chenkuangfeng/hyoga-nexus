"""PostgreSQL 队列。由统一计划任务表驱动定时调度。"""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from psycopg import Connection
from psycopg.types.json import Jsonb

from . import schedules
from .collection import engine, plans, pools, universe
from .config import Settings


def run_schedule_now(
    db: Connection,
    code: str,
    idempotency_key: str,
    *,
    initialize=False,
    retry_from=None,
    fill=None,
) -> int | None:
    """按计划任务编码立即手动触发一次执行；任务不存在返回 None，空清单或忙碌抛 ValueError。"""
    row = db.execute(
        "SELECT code,kind FROM schedule_task WHERE code=%s FOR UPDATE", (code,)
    ).fetchone()
    if not row:
        return None
    if row["kind"] == "collection":
        job_id = engine.enqueue(
            db,
            code,
            f"collection:{code}:"
            + (
                f"fill:{fill}:"
                if fill
                else f"retry:{retry_from}:"
                if retry_from is not None
                else "initialize:"
                if initialize
                else "manual:"
            )
            + idempotency_key,
            "manual",
            initialize=initialize,
            retry_from=retry_from,
            fill=fill,
            operation=None if initialize or fill or retry_from is not None else "history",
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
    local = current.astimezone(ZoneInfo(schedules.DEFAULT_TIMEZONE))
    managed = plans.schedule(db, local)
    due_rows = db.execute(
        """SELECT code,kind,schedule_type,schedule_config,timezone,next_run_at
           FROM schedule_task
           WHERE enabled = true AND next_run_at IS NOT NULL AND next_run_at <= %s
           ORDER BY CASE code WHEN 'reference' THEN 1 WHEN 'universe' THEN 2 WHEN 'prices' THEN 3 ELSE 4 END
           FOR UPDATE SKIP LOCKED""",
        (current,),
    ).fetchall()

    for row in due_rows:
        tz_name = row["timezone"] or schedules.DEFAULT_TIMEZONE
        slot_local = row["next_run_at"].astimezone(ZoneInfo(tz_name))
        slot_stamp = slot_local.strftime("%Y%m%d%H%M")
        # 前置行情仍在执行时保留到期槽位，下一轮继续检查。
        if (
            row["code"] in ("prices", "flows", "universe", "boards")
            and (row["code"] != "flows" or {"筹码分布","资金分档"}.intersection(
                (row["schedule_config"].get("collection") or {}).get("datasets",[])
            ))
            and db.execute(
                """SELECT 1 FROM job WHERE schedule_code=%s AND state IN ('queued','running')""",
                ("reference" if row["code"] in ("universe", "boards") else "universe",),
            ).fetchone()
        ):
            continue
        if row["kind"] == "collection":
            remaining = [
                d
                for d in row["schedule_config"]
                .get("collection", {})
                .get("datasets", [])
                if plans.category(row["code"], d) not in managed
            ]
            engine.enqueue(
                db,
                row["code"],
                f"collection:{row['code']}:auto:{slot_stamp}",
                "scheduled",
                now=local,
                only=remaining if managed else None,
                operation="history",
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

    pools.follow_today(db, local, managed)


def claim(db: Connection) -> dict | None:
    """并发跳过锁定行。过期任务最多尝试三次，每次领取递增代次。"""
    # 仅串行化领取事务，避免不同事务逆序提交入队时两个 Worker 各自看到不同候选。
    if not db.execute(
        "SELECT pg_try_advisory_xact_lock(7019, 'job'::regclass::int) AS acquired"
    ).fetchone()["acquired"]:
        return None
    db.execute("""UPDATE job SET state='failed',error='lease_exhausted',lease_until=NULL,finished_at=now()
        WHERE state='running' AND generation>=3 AND lease_until<=now()""")
    task = db.execute("""UPDATE job SET state='running',generation=generation+1,
        dataset_progress=CASE WHEN payload ? 'auto_resume' THEN dataset_progress END,
        lease_until=now()+interval '30 seconds',progress=greatest(progress,10)
        WHERE id=(SELECT id FROM job q WHERE (state='queued' OR
        (state='running' AND lease_until<=now() AND generation<3))
        AND NOT EXISTS (
          SELECT 1 FROM job parent WHERE parent.id=(q.payload->>'directory_job')::bigint
            AND parent.state IN ('queued','running'))
        AND NOT EXISTS (
          SELECT 1 FROM job prior
          WHERE prior.id <> q.id AND prior.state IN ('queued','running')
            AND (NOT (prior.payload ? 'selected_members' AND q.payload ? 'selected_members')
                 OR prior.payload->'selected_members' ?| ARRAY(SELECT jsonb_object_keys(q.payload->'selected_members')))
            AND (prior.state='running' OR (prior.id<q.id AND q.state='queued'))
            AND (prior.payload #> '{selection,datasets}' ?|
                 ARRAY(SELECT jsonb_array_elements_text(q.payload #> '{selection,datasets}'))
              OR (prior.payload #> '{selection,datasets}' ? '交易状态'
                  AND q.payload #> '{selection,datasets}' ? '日线')
              OR ((prior.schedule_code='universe' OR prior.payload #> '{selection,datasets}' ? '日线')
                  AND q.payload #> '{selection,datasets}' ?| ARRAY['技术指标','筹码分布'])))
        ORDER BY CASE WHEN q.schedule_code='flows'
            AND q.payload #> '{selection,datasets}' ?| ARRAY['龙虎榜','席位']
            AND EXISTS(SELECT FROM job h WHERE h.state='running' AND h.schedule_code='universe')
            THEN 0 ELSE 1 END, id LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING id,generation,payload,kind,schedule_code,trigger_type,created,
        dataset_progress AS resume_progress, CASE WHEN payload ? 'auto_resume' THEN progress END AS resume_floor,
        CASE WHEN payload ? 'plan_code' THEN completed_units END AS saved_unit""").fetchone()

    if (
        task
        and task["payload"].get("directory_job")
        and "member_targets" not in task["payload"]
    ):
        _freeze_members(db, task)
    return task


def _freeze_members(db: Connection, task: dict) -> None:
    """在首次领取时固定同批目录结果。租约接管复用原名单，目录失败不回退到示例。"""
    payload = task["payload"]
    parent = db.execute(
        "SELECT state,result,payload FROM job WHERE id=%s AND schedule_code='reference'",
        (payload["directory_job"],),
    ).fetchone()

    def names(ds):
        directory = "同花顺板块目录"
        if not parent:
            return []
        if directory in parent["payload"]["selection"]["datasets"]:
            rows = [r for r in parent["result"] or [] if r.get("dataset") == directory]
            if not rows or parent["state"] not in ("succeeded", "partial") or any(r.get("error") for r in rows):
                return []
        return universe.directory(db, {"datasets": [ds]}, end).get(ds, [])

    end = date.fromisoformat(payload["end"])
    payload["member_targets"] = {ds: names(ds) for ds in universe.full_boards(payload["selection"])}
    db.execute("UPDATE job SET payload=%s WHERE id=%s", (Jsonb(payload), task["id"]))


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


def score_after_close(settings: Settings) -> None:
    """分钟轮询单独提交，评分失败不能回滚已派发的采集任务。"""
    from .scoring.store import automatic_scores

    with settings.db() as db:
        if not db.execute(
            "SELECT 1 FROM job WHERE schedule_code IN ('universe','prices') AND state IN ('queued','running')"
        ).fetchone():
            automatic_scores(db)

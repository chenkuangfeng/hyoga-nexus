"""PostgreSQL 队列。由统一计划任务表驱动定时调度。"""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from psycopg import Connection
from psycopg.types.json import Jsonb

from . import schedules
from .collection import engine, plans, pools, universe
from .config import Settings


def schedule(db: Connection, now: datetime | None = None) -> None:
    """扫描已启用且到期的计划任务并派发执行；空范围不派发。"""
    current = (
        datetime.now(UTC)
        if now is None
        else (now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC))
    )
    local = current.astimezone(ZoneInfo(schedules.DEFAULT_TIMEZONE))
    managed = plans.schedule(db, local)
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
              OR ((prior.payload #> '{selection,datasets}' ? '日线')
                  AND q.payload #> '{selection,datasets}' ?| ARRAY['技术指标','筹码分布'])))
        ORDER BY CASE WHEN q.payload->>'plan_code'='capital'
            AND q.payload #> '{selection,datasets}' ?| ARRAY['龙虎榜','席位']
            AND EXISTS(SELECT FROM job h WHERE h.state='running' AND h.payload #> '{selection,datasets}' ? '日线')
            THEN 0 ELSE 1 END, id LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING id,generation,payload,kind,dataset_key,trigger_type,created,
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
        "SELECT state,result,payload FROM job WHERE id=%s AND payload->>'unit_dataset'='同花顺板块目录'",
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
            "SELECT 1 FROM job WHERE dataset_key LIKE 'close/%' AND state IN ('queued','running')"
        ).fetchone():
            automatic_scores(db)

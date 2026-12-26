"""PostgreSQL 队列。本地计划与联网日线分开派发。"""

from psycopg import Connection
from psycopg.types.json import Jsonb

from . import sync
from .config import Settings
from .service import audit, preview


def submit(db: Connection, key: str) -> int:
    """同键返回原任务，首次提交时冻结清单。调度和手动请求分命名空间。"""
    payload = db.execute("SELECT mode,symbols FROM pool ORDER BY id").fetchall()
    row = db.execute(
        "INSERT INTO job(request_key,payload) VALUES(%s,%s) ON CONFLICT DO NOTHING RETURNING id",
        (key, Jsonb(payload)),
    ).fetchone()
    if row:
        audit(db, "plan_submitted")
        return row["id"]
    return db.execute("SELECT id FROM job WHERE request_key=%s", (key,)).fetchone()[
        "id"
    ]


def schedule(db: Connection) -> None:
    """北京时间每日生成一次本地预览；未创建清单时不派发。"""
    if db.execute("SELECT 1 FROM pool LIMIT 1").fetchone():
        day = db.execute(
            "SELECT (now() AT TIME ZONE 'Asia/Shanghai')::date AS day"
        ).fetchone()["day"]
        submit(db, f"daily:{day}")
        if db.execute("""SELECT 1 FROM owner_account WHERE daily_sync
           AND extract(hour FROM now() AT TIME ZONE 'Asia/Shanghai')>=18""").fetchone():
            sync.enqueue(db, f"sync:auto:{day}")


def claim(db: Connection) -> dict | None:
    """并发跳过锁定行。过期任务最多尝试三次，每次领取递增代次。"""
    db.execute("""UPDATE job SET state='failed',error='lease_exhausted',lease_until=NULL
        WHERE state='running' AND generation>=3 AND lease_until<=now()""")
    return db.execute("""UPDATE job SET state='running',generation=generation+1,
        lease_until=now()+interval '30 seconds',progress=10
        WHERE id=(SELECT id FROM job WHERE state='queued' OR
        (state='running' AND lease_until<=now() AND generation<3)
        ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING id,generation,payload,kind""").fetchone()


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
      lease_until=CASE WHEN %s='running' THEN clock_timestamp()+interval '30 seconds' END
      WHERE id=%s AND generation=%s AND state='running' AND lease_until>clock_timestamp()""",
            (
                progress,
                state,
                Jsonb(result) if result is not None else None,
                error,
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

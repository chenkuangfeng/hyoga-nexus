"""手工与自动队列共用执行器。重启可重领，取消后丢弃计算。"""

import logging
from datetime import datetime

from psycopg.types.json import Jsonb

from ...market.windows import ZONE, cutoff
from ...scoring.composite import store
from ..store import Gap
from . import engine


def enqueue(db, kind, day, spec, scheduled=None):
    """合并并发请求，自动计划同日只入队一次。"""
    row = db.execute(
        """INSERT INTO work_run(kind,day,spec,scheduled)
       VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
        (kind, day, Jsonb(spec), scheduled),
    ).fetchone()
    return (
        row
        or db.execute(
            "SELECT id FROM work_run WHERE day=%s AND kind=%s AND spec=%s ORDER BY id DESC LIMIT 1",
            (day, kind, Jsonb(spec)),
        ).fetchone()
    )


def schedule(db, now):
    """仅在交易日盘后执行显式启用的计划。"""
    plan = db.execute("SELECT * FROM pick_plan WHERE active").fetchone()
    if not plan or now.strftime("%H:%M") < plan["spec"]["at"] or now.hour >= 22:
        return
    day = cutoff(now)
    if (
        day == now.date()
        and db.execute(
            "SELECT 1 FROM trade_calendar WHERE market='SH' AND business_date=%s AND is_open",
            (day,),
        ).fetchone()
        and not db.execute(
            "SELECT 1 FROM work_run WHERE scheduled=%s AND day=%s", (plan["id"], day)
        ).fetchone()
    ):
        enqueue(db, "pick", day, plan["spec"], plan["id"])


def tick(cfg):
    """计算与结果落库同一事务，状态条件写避免取消与自动发布竞态。"""
    with cfg.db() as db:
        if not db.execute(
            "SELECT pg_try_advisory_lock(7043,'work_run'::regclass::int) ok"
        ).fetchone()["ok"]:
            return False
        with cfg.db() as claim:
            row = claim.execute("""UPDATE work_run SET state='running',problem=NULL WHERE id=(
              SELECT id FROM work_run WHERE state IN ('queued','running')
              AND (retry_at IS NULL OR retry_at<=now()) ORDER BY id LIMIT 1 FOR UPDATE) RETURNING *""").fetchone()
        if not row:
            return False
        try:
            with cfg.db() as task:
                if row["scheduled"] and (
                    datetime.now(ZONE).date() != row["day"]
                    or datetime.now(ZONE).hour >= 22
                ):
                    raise Gap("已过自动执行窗口")
                if row["kind"] == "score":
                    result = store.calculate(task, row["day"], row["spec"])
                else:

                    def save(state):
                        # 规则报告和步骤一起提交，进程重启后不引用未提交的报告。
                        if not task.execute(
                            "UPDATE work_run SET result=%s WHERE id=%s AND state='running'",
                            (Jsonb(state), row["id"]),
                        ).rowcount:
                            raise Cancelled()
                        task.commit()

                    result = engine.calculate(
                        task, row["day"], row["spec"], row["result"], save
                    )
                if not task.execute(
                    """UPDATE work_run SET state='done',result=%s WHERE id=%s
                  AND state='running'""",
                    (Jsonb(result), row["id"]),
                ).rowcount:
                    raise Cancelled()
                if (
                    row["scheduled"]
                    and row["spec"]["publish"]
                    and task.execute(
                        "SELECT 1 FROM pick_plan WHERE active AND id=%s FOR SHARE",
                        (row["scheduled"],),
                    ).fetchone()
                ):
                    engine.release(task, dict(row, result=result))
        except Cancelled:
            pass
        except Exception as exc:
            now = datetime.now(ZONE)
            retry = bool(
                row["scheduled"]
                and isinstance(exc, Gap)
                and now.date() == row["day"]
                and now.hour < 22
            )
            if not isinstance(exc, Gap):
                logging.getLogger(__name__).exception("工作台任务失败")
            db.execute(
                """UPDATE work_run SET state=%s,problem=%s,retry_at=now()+interval '5 minutes'
                WHERE id=%s AND state='running'""",
                (
                    "queued" if retry else "error",
                    str(exc) if isinstance(exc, Gap) else "计算失败，请检查后台日志",
                    row["id"],
                ),
            )
        return True


class Cancelled(Exception):
    """中止保存点中的评分或选股写入。"""

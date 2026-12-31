"""个人工作台智能选股。手动与定时执行共享事务锁，失败后不替换历史版本。"""

from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException
from psycopg import Connection
from psycopg.types.json import Jsonb

from ..market.windows import ZONE, cutoff
from ..service import audit
from .engine import Rules
from .store import Gap, calendar, publish, settle


def execute(db, now, manual=False):
    """日历或输入未齐保留诊断。自动每五分钟重试，事务中止后下轮可恢复。"""
    if not db.execute(
        "SELECT pg_try_advisory_xact_lock(7041,'selection_run'::regclass::int) ok"
    ).fetchone()["ok"]:
        return {"error": "已有选股任务运行中"}
    state = db.execute("SELECT * FROM selection_settings FOR UPDATE").fetchone()
    rules = Rules(**state["spec"])
    if (
        not manual
        and state["attempted_at"]
        and now - state["attempted_at"] < timedelta(minutes=5)
    ):
        return
    end = cutoff(now)
    settle(db, end)
    result = {}
    if manual or rules.automatic:
        try:
            days = calendar(db, end, rules.include_bj)
            if manual or (
                days[-1] == end
                and not db.execute(
                    "SELECT 1 FROM selection_run WHERE day=%s AND report->'rules'=%s",
                    (end, Jsonb(rules.model_dump(exclude={"automatic"}))),
                ).fetchone()
            ):
                result["id"] = publish(db, days, rules)
        except Gap as exc:
            result["error"] = str(exc)
    db.execute(
        "UPDATE selection_settings SET attempted_at=%s,diagnostic=%s",
        (now, result.get("error")),
    )
    return result


def tick(cfg):
    """独立后台轮询，仅在配置自动运行或已有待跟踪报告时进入。"""
    from .workflows.queue import schedule

    with cfg.db() as db:
        schedule(db, datetime.now(ZONE))
    with cfg.db() as db:
        if db.execute("""SELECT 1 FROM selection_settings WHERE
            spec->>'automatic'='true' OR EXISTS(SELECT FROM selection_run)""").fetchone():
            execute(db, datetime.now(ZONE))


def router(authenticated):
    """复用工作台登录会话和写保护。历史接口只读取已冻结的报告。"""
    api = APIRouter(prefix="/api/v1/selection")

    @api.get("")
    def directory(db: Connection = authenticated):
        state = db.execute("SELECT * FROM selection_settings").fetchone()
        runs = db.execute("""SELECT id,day,created_at,report->'rules'->'include_bj' bj
            FROM selection_run ORDER BY day DESC,id DESC""").fetchall()
        return {
            "rules": Rules(**state["spec"]),
            "error": state["diagnostic"],
            "runs": runs,
        }

    @api.put("/settings")
    def settings(body: Rules, db: Connection = authenticated):
        db.execute(
            "UPDATE selection_settings SET spec=%s,diagnostic=NULL,attempted_at=NULL",
            (Jsonb(body.model_dump()),),
        )
        audit(db, "selection.settings")
        return body

    @api.post("/run")
    def run(db: Connection = authenticated):
        result = execute(db, datetime.now(ZONE), True)
        audit(db, "selection.run")
        return result

    @api.get("/{run_id}")
    def detail(run_id: int, db: Connection = authenticated):
        record = db.execute(
            "SELECT day,report-'hits'-'universe' report FROM selection_run WHERE id=%s",
            (run_id,),
        ).fetchone()
        if not record:
            raise HTTPException(404, "selection_missing")
        report = record["report"]
        prior = db.execute(
            """SELECT day,report->'pool' pool FROM selection_run
            WHERE day<%s AND id<%s AND report->'rules'=%s ORDER BY day DESC,id DESC LIMIT 1""",
            (record["day"], run_id, Jsonb(report["rules"])),
        ).fetchone()
        outcomes = db.execute(
            "SELECT horizon,target,returns FROM selection_outcome WHERE run_id=%s ORDER BY horizon",
            (run_id,),
        ).fetchall()
        return dict(**record, prior=prior, outcomes=outcomes)

    return api

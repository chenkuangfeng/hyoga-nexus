"""工作台流程、发布与批量评分。所有实验引用均在服务端核验。"""

from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ...market.windows import ZONE, cutoff
from ...quant.basket import approved
from ...service import audit
from ...watchlist import SymbolStr
from ..engine import Rules
from ..store import Gap, calendar
from .engine import release
from .queue import enqueue


class Config(BaseModel, extra="forbid"):
    """流程配置。AI 为纯界面占位，服务端拒绝附加执行指令。"""

    mode: Literal["normal", "event", "joint"] = "normal"
    screens: list[int] = Field(default_factory=list, max_length=5)
    logic: Literal["any", "all"] = "any"
    priority: Literal["event", "quant"] = "event"
    minimum: float = Field(0, ge=0, le=100)
    factors: list[int] = Field(default_factory=list, max_length=8)
    validation: int | None = None
    at: str = Field("18:30", pattern=r"^(18|19|20|21):[0-5][0-9]$")
    automatic: bool = False
    publish: bool = False


class Batch(BaseModel, extra="forbid"):
    """手动评分范围，未指定代码则冻结当前全部自选。"""

    symbols: list[SymbolStr] | None = Field(None, min_length=1, max_length=10000)
    factors: list[int] = Field(default_factory=list, max_length=8)
    day: date | None = None
    technical: str | None = None
    bj: bool = True


def freeze(db, body):
    """评分和流程都只接受截止日已完成的实验。"""
    today = cutoff(datetime.now(ZONE))
    if isinstance(body, Batch):
        day = body.day or today
        if day > today:
            raise Gap("评分日尚未收盘")
        pool = {
            r["symbol"]
            for r in db.execute("SELECT symbol FROM watchlist_item FOR SHARE")
        }
        symbols = set(body.symbols or pool)
        if not symbols or symbols - pool:
            raise Gap("请选择有效自选股")
        version = db.execute(
            "SELECT version FROM score_rule WHERE version=%s"
            if body.technical
            else "SELECT version FROM score_rule WHERE active",
            (body.technical,) if body.technical else (),
        ).fetchone()
        if not version:
            raise Gap("缺少技术评分版本")
        if not body.day:
            latest = db.execute(
                "SELECT max(business_date) AS day FROM trade_calendar WHERE is_open AND market=ANY(%s) AND business_date<=%s",
                (sorted({s[:2] for s in symbols}), today),
            ).fetchone()["day"]
            day = latest or day
        return day, {
            "symbols": sorted(symbols),
            "technical": version["version"],
            "bj": body.bj,
            "factors": approved(db, body.factors, day, body.bj),
        }
    rules = Rules(
        **db.execute("SELECT spec FROM selection_settings").fetchone()["spec"]
    )
    if body.validation is not None:
        record = db.execute(
            """SELECT result FROM quant_experiment WHERE id=%s AND state='done'
            AND request->'params'->>'kind' IN ('optimize','replay')""",
            (body.validation,),
        ).fetchone()
        result = record["result"] if record else {}
        best = result.get("trials", [{}])[result.get("best", 0)]
        if not best.get("passed"):
            raise Gap("策略未通过独立测试")
        rules = Rules(**best["rules"])
    elif body.automatic:
        raise Gap("启用计划前请选择已验证策略")
    day = calendar(db, today, rules.include_bj, 1)[0]
    if body.validation and result.get("end", "") >= str(day):
        raise Gap("独立测试必须早于选股日")
    if body.minimum and not body.factors:
        raise Gap("请先选择因子组合")
    screens = db.execute(
        "SELECT id,name,spec FROM screen_strategy WHERE id=ANY(%s) ORDER BY id",
        (body.screens,),
    ).fetchall()
    if len(screens) != len(body.screens):
        raise Gap("条件策略已变化，请重新选择")
    return day, dict(
        body.model_dump(),
        filters=screens,
        rules=rules.model_dump(),
        factors=approved(db, body.factors, day, rules.include_bj),
    )


def router(authenticated):
    """读写沿用个人工作台会话及写保护。"""
    api = APIRouter(prefix="/api/v1")

    @api.get("/workbench/summary/recent")
    def summary(db: Connection = authenticated):
        """计划与任务中心共用轻量摘要，不返回候选或个人清单。"""
        return {
            "runs": db.execute("""SELECT id,day,kind,state,problem,scheduled FROM work_run
                       ORDER BY id DESC LIMIT 30""").fetchall(),
            "plan": db.execute(
                "SELECT id,jsonb_build_object('at',spec->>'at') spec FROM pick_plan WHERE active"
            ).fetchone(),
        }

    @api.get("/workbench/{kind}")
    def directory(kind: Literal["pick", "score"], db: Connection = authenticated):
        return {
            "runs": db.execute(
                """SELECT id,day,state,problem,scheduled,created_at,
            CASE WHEN state='done' THEN '已完成' WHEN result ? 'quant' THEN '最终风控'
            WHEN result ? 'events' THEN '深度量化' WHEN result ? 'pool' THEN '龙虎榜量化'
            ELSE '数据检查与策略初筛' END AS stage FROM work_run
            WHERE kind=%s ORDER BY id DESC LIMIT 100""",
                (kind,),
            ).fetchall(),
            "screens": db.execute(
                "SELECT id,name FROM screen_strategy ORDER BY pinned DESC,id DESC"
            ).fetchall(),
            "plans": db.execute(
                "SELECT * FROM pick_plan ORDER BY id DESC LIMIT 30"
            ).fetchall(),
            "experiments": db.execute("""SELECT id,request->'params'->>'kind' kind,request->'params'->>'factor' factor,
             request->'params'->>'end' AS through,request->'rules'->'include_bj' bj,
             result->'trials'->((result->>'best')::int)->'passed' passed,CASE WHEN request->'params'->>'event_factor' IS NULL THEN result->'periods' END periods
             FROM quant_experiment WHERE state='done' AND request->'params'->>'kind' IN ('factor','replay','optimize')
             ORDER BY id DESC LIMIT 200""").fetchall(),
        }

    @api.get("/workbench/runs/{job}")
    def read(job: int, db: Connection = authenticated):
        row = db.execute("SELECT * FROM work_run WHERE id=%s", (job,)).fetchone()
        if not row:
            raise HTTPException(404, "quant_missing")
        return row

    @api.post("/workbench/runs/{job}/cancel")
    def cancel(job: int, db: Connection = authenticated):
        if not db.execute(
            "UPDATE work_run SET state='cancelled' WHERE id=%s AND state IN ('queued','running')",
            (job,),
        ).rowcount:
            raise HTTPException(409, "quant_finished")
        audit(db, "workbench.cancel")
        return {"id": job}

    @api.get("/watchlist/composite")
    def latest_scores(db: Connection = authenticated):
        """主表仅展示同一评分日的最近版本，不跨日拼榜。"""
        return db.execute("""WITH current_scores AS (
              SELECT c.* FROM composite_score c JOIN watchlist_item USING(symbol)
              WHERE version='v1')
            SELECT DISTINCT ON(symbol) symbol,day,detail->'total' AS total,
              detail->'scores'->'量化' AS quant,detail->'coverage' AS coverage
            FROM current_scores WHERE day=(SELECT max(day) FROM current_scores)
            ORDER BY symbol,created_at DESC""").fetchall()

    @api.post("/watchlist/composite/runs", status_code=202)
    def score(body: Batch, db: Connection = authenticated):
        try:
            audit(db, "composite.run")
            return enqueue(db, "score", *freeze(db, body))
        except Gap as exc:
            raise HTTPException(422, str(exc)) from exc

    @api.post("/selection/workflows")
    def plan(body: Config, db: Connection = authenticated):
        try:
            _, spec = freeze(db, body)
        except Gap as exc:
            raise HTTPException(422, str(exc)) from exc
        db.execute("LOCK TABLE pick_plan IN SHARE ROW EXCLUSIVE MODE")
        db.execute("UPDATE pick_plan SET active=false WHERE active")
        audit(db, "pick.configure")
        return db.execute(
            "INSERT INTO pick_plan(spec,active) VALUES(%s,%s) RETURNING id",
            (Jsonb(spec), body.automatic),
        ).fetchone()

    @api.post("/selection/workflows/{version}/runs", status_code=202)
    def run(version: int, db: Connection = authenticated):
        plan = db.execute(
            "SELECT spec FROM pick_plan WHERE id=%s", (version,)
        ).fetchone()
        if not plan:
            raise HTTPException(404, "quant_missing")
        spec = plan["spec"]
        try:
            day = calendar(
                db, cutoff(datetime.now(ZONE)), spec["rules"]["include_bj"], 1
            )[0]
        except Gap as exc:
            raise HTTPException(422, str(exc)) from exc
        audit(db, "pick.run")
        return enqueue(db, "pick", day, dict(spec, version=version))

    @api.post("/selection/runs/{job}/publish")
    def publish(job: int, db: Connection = authenticated):
        row = db.execute(
            "SELECT * FROM work_run WHERE id=%s AND kind='pick' AND state='done' FOR UPDATE",
            (job,),
        ).fetchone()
        if not row:
            raise HTTPException(409, "quant_finished")
        try:
            release(db, row)
        except Gap as exc:
            raise HTTPException(409, str(exc)) from exc
        audit(db, "pick.publish")
        return {"id": job}

    @api.get("/picks")
    def picks(db: Connection = authenticated):
        return db.execute("""SELECT p.id,p.day,p.published_at,w.result->'items' items,
            a.returns AS short_returns,b.returns AS normal_returns FROM pick_release p JOIN work_run w USING(id)
            LEFT JOIN selection_outcome a ON a.run_id=p.run_id AND a.horizon=3
            LEFT JOIN selection_outcome b ON b.run_id=p.run_id AND b.horizon=5
            WHERE p.active ORDER BY p.day DESC LIMIT 250""").fetchall()

    return api

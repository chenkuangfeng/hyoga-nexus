"""单机量化队列。事务锁与结果条件写入防止多实例重复发布。"""

import logging
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..market.windows import ZONE, cutoff
from ..selection.engine import Rules
from ..selection.store import Gap
from ..service import audit
from .assistant import Idea, adopt, draft, explain
from .factors import registry


class Experiment(BaseModel, extra="forbid"):
    """区间按所选市场共同交易日计，结束日不可超出已收盘范围。"""

    kind: Literal["factor", "replay", "optimize", "market", "personal"]
    symbol: str | None = Field(None, pattern=r"^(SH|SZ|BJ)\.[0-9]{6}$")
    draft_rules: Rules | None = None
    days: int = Field(120, ge=45, le=1260)
    end: date | None = None
    factor: str = Field("ROC20", max_length=80)
    event_factor: str | None = Field(None, max_length=20)
    event_market: Literal["SH", "SZ", "BJ"] = "SH"
    cost: float = Field(10, ge=0, le=500)


def calculate(db, req, rules, parent):
    """历史任务与每日清单共享数据口径，独立保存结果。"""
    from .data import panel
    from .research import experiment, factor_report

    if req.kind == "personal":
        from .personal import fit_personal

        return fit_personal(db, parent, req.symbol)
    inputs = panel(db, req.end, rules, req.days)
    if req.kind == "market":
        from .training import market

        return market(db, inputs, rules)
    if req.kind == "factor":
        if req.event_factor:
            from .event_panel import report

            return report(db, inputs, req)
        return factor_report(inputs, req.factor)
    return experiment(db, inputs, rules, req.kind == "optimize", req.cost)


def tick(cfg):
    """保持会话级互斥直至任务结束。重启优先恢复已领取且无持有者的任务。"""
    with cfg.db() as guard:
        if not guard.execute(
            "SELECT pg_try_advisory_lock(7042,'quant_experiment'::regclass::int) ok"
        ).fetchone()["ok"]:
            return False
        with cfg.db() as db:
            row = db.execute("""UPDATE quant_experiment SET state='running' WHERE id=(
                SELECT id FROM quant_experiment WHERE state IN ('queued','running') ORDER BY id LIMIT 1 FOR UPDATE)
                RETURNING id,request""").fetchone()
        if not row:
            return False
        error = None
        result = None
        try:
            with cfg.db() as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                result = calculate(
                    db,
                    Experiment(**row["request"]["params"]),
                    Rules(**row["request"]["rules"]),
                    row["request"].get("parent"),
                )
        except Gap as exc:
            error = str(exc)
        except (ImportError, OSError):
            error = "缺少研究依赖或运行环境不可用，请检查 prediction 依赖和日志"
            logging.getLogger(__name__).exception("量化运行环境异常")
        except Exception:
            logging.getLogger(__name__).exception("量化任务失败 %s", row["id"])
            error = "研究失败，请按任务编号检查服务日志"
        if not guard.execute(
            "SELECT id FROM quant_experiment WHERE id=%s AND state='running' FOR UPDATE",
            (row["id"],),
        ).fetchone():
            return True
        # 模型、逐股记录和报告一起提交。写入失败回滚到保存点，避免坏任务反复阻塞队列。
        try:
            with guard.transaction():
                if isinstance(result, tuple):
                    from .training import install

                    result, artifact, history = result
                    params = row["request"]["params"]
                    install(
                        guard,
                        row["id"],
                        params.get("symbol") or "market",
                        date.fromisoformat(params["end"]),
                        artifact,
                        history,
                        row["request"].get("parent"),
                    )
                guard.execute(
                    """UPDATE quant_experiment SET state=%s,finished_at=clock_timestamp(),result=%s,error=%s
                    WHERE id=%s AND state='running'""",
                    ("error" if error else "done", Jsonb(result), error, row["id"]),
                )
        except Exception:
            logging.getLogger(__name__).exception("研究结果保存失败 %s", row["id"])
            guard.execute(
                """UPDATE quant_experiment SET state='error',finished_at=clock_timestamp(),
                error='研究结果保存失败，请检查服务日志' WHERE id=%s AND state='running'""",
                (row["id"],),
            )
    return True


def router(authenticated, cfg):
    """复用个人工作台会话，实验只读本地行情。"""
    api = APIRouter(prefix="/api/v1/quant")

    @api.get("")
    def directory(db: Connection = authenticated):
        rows = db.execute(
            "SELECT id,state,created_at,request,error FROM quant_experiment ORDER BY id DESC LIMIT 100"
        ).fetchall()
        from .models import TASKS

        models = db.execute(
            """SELECT id,scope,parent,through,active FROM quant_model ORDER BY active DESC,id DESC LIMIT 300"""
        ).fetchall()
        return {
            "ai": bool(cfg.dragon_model),
            "factors": registry(),
            "jobs": rows,
            "models": models,
            "tasks": TASKS,
        }

    @api.post("/runs", status_code=202)
    def submit(body: Experiment, db: Connection = authenticated):
        end = cutoff(datetime.now(ZONE))
        if (
            body.end
            and body.end > end
            or body.factor not in registry()
            or body.factor.startswith("dragon.")
            or (
                body.event_factor is not None
                and (
                    body.kind != "factor"
                    or body.event_factor not in registry()
                    or not body.event_factor.startswith("dragon.")
                    or body.event_factor.startswith("dragon.F")
                    or body.days > 310
                )
            )
        ):
            raise HTTPException(422, "invalid_input")
        body.end = body.end or end
        rules = Rules(
            **db.execute("SELECT spec FROM selection_settings").fetchone()["spec"]
        )
        if body.event_factor and body.event_market == "BJ" and not rules.include_bj:
            raise HTTPException(422, "invalid_input")
        if body.draft_rules:
            if (
                body.kind not in ("replay", "optimize")
                or body.draft_rules.include_bj != rules.include_bj
            ):
                raise HTTPException(409, "quant_review")
            rules = body.draft_rules
        data = {"params": body.model_dump(mode="json"), "rules": rules.model_dump()}
        if body.kind == "personal":
            parent = db.execute(
                "SELECT id,through FROM quant_model WHERE active AND scope='market' FOR SHARE"
            ).fetchone()
            if not body.symbol or not parent:
                raise HTTPException(409, "quant_parent")
            data["parent"] = parent["id"]
            data["params"]["end"] = str(parent["through"])
        elif body.symbol:
            raise HTTPException(422, "invalid_input")
        audit(db, "quant.create")
        return db.execute(
            "INSERT INTO quant_experiment(request) VALUES(%s) RETURNING id",
            (Jsonb(data),),
        ).fetchone()

    @api.get("/runs/{job}")
    def read(job: int, db: Connection = authenticated):
        row = db.execute(
            "SELECT * FROM quant_experiment WHERE id=%s", (job,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "quant_missing")
        return row

    @api.post("/runs/{job}/cancel")
    def cancel(job: int, db: Connection = authenticated):
        row = db.execute(
            """UPDATE quant_experiment SET state='cancelled',finished_at=now()
          WHERE id=%s AND state IN ('queued','running') RETURNING id""",
            (job,),
        ).fetchone()
        if not row:
            raise HTTPException(409, "quant_finished")
        audit(db, "quant.cancel")
        return row

    @api.post("/models/{job}/release")
    def release(job: int, enabled: bool, db: Connection = authenticated):
        """显式切换版本，必须通过独立实验检查；原版本与审核轨迹保留。"""
        db.execute("SELECT pg_advisory_xact_lock(7043,'quant_model'::regclass::int)")
        row = db.execute(
            """SELECT m.*,e.result FROM quant_model m JOIN quant_experiment e USING(id)
            WHERE m.id=%s FOR UPDATE""",
            (job,),
        ).fetchone()
        from .personal import CONTRACT

        if (
            enabled
            and row
            and row["parent"]
            and row["artifact"].get("contract") != CONTRACT
        ):
            raise HTTPException(409, "quant_review")
        if not row or (enabled and not row["result"].get("passed")):
            raise HTTPException(409, "quant_review")
        if (
            enabled
            and row["parent"]
            and not db.execute(
                "SELECT id FROM quant_model WHERE id=%s AND active", (row["parent"],)
            ).fetchone()
        ):
            raise HTTPException(409, "quant_review")
        if row["active"] != enabled:
            if row["scope"] == "market":
                db.execute("UPDATE quant_model SET active=false WHERE active")
            else:
                db.execute(
                    "UPDATE quant_model SET active=false WHERE scope=%s AND active",
                    (row["scope"],),
                )
            db.execute("UPDATE quant_model SET active=%s WHERE id=%s", (enabled, job))
            db.execute(
                "INSERT INTO quant_release(model_id,enabled) VALUES(%s,%s)",
                (job, enabled),
            )
            audit(db, "quant.release")
        return {"active": enabled}

    @api.get("/stocks/{symbol}")
    def stock(symbol: str, db: Connection = authenticated):
        from .personal import profile

        return profile(db, symbol)

    @api.post("/draft")
    def propose(body: Idea, db: Connection = authenticated):
        return draft(db, cfg.dragon_model, body)

    @api.post("/explain/{run}")
    def interpret(run: int, db: Connection = authenticated):
        return explain(db, cfg.dragon_model, run)

    @api.post("/runs/{job}/adopt")
    def apply_rules(job: int, db: Connection = authenticated):
        return adopt(db, job)

    return api

"""研究目录、任务提交、模型审核和场景订阅。计算由独立队列执行。"""

from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException
from psycopg import Connection
from psycopg.types.json import Jsonb

from ..market.windows import ZONE, cutoff
from ..service import audit
from .configuration import Dataset, Experiment, Learning
from .factors import BASE, known, registry
from .failed_runs import delete_failed, mark_deletable
from .signals import contract
from .templates import TEMPLATES
from .universe import freeze_pool


def router(authenticated):
    """复用个人工作台会话，实验只读本地行情。"""
    api = APIRouter(prefix="/api/v1/quant")
    from .recipes import freeze, register

    register(api, authenticated)
    from . import custom, definitions

    definitions.register(api, authenticated)

    custom.register(api, authenticated)

    @api.get("")
    def directory(db: Connection = authenticated):
        rows = db.execute(
            """SELECT id,state,created_at,request,error, result->'progress' progress,result->'completed' completed FROM quant_experiment ORDER BY id DESC LIMIT 100"""
        ).fetchall()

        models = db.execute(
            """SELECT id,scope,parent,through,active,artifact->'learning' learning FROM quant_model ORDER BY active DESC,id DESC LIMIT 300"""
        ).fetchall()
        return {
            "strategy_templates": TEMPLATES,
            # 仅单因子全段检验可直接并列显示，排除联合检验与分段挖掘。
            "checks": {
                r["factor"]: r
                for r in db.execute(
                    """SELECT DISTINCT ON (request->'params'->>'factor')
                    request->'params'->>'factor' AS factor,id,
                    request->'params'->>'end' AS as_of, result->'rank_ic' AS ic,
                    result->'icir' AS icir
                FROM quant_experiment WHERE state='done' AND request->'params'->>'kind'='factor'
                    AND request->'params'->>'event_factor' IS NULL AND result ? 'rank_ic'
                ORDER BY request->'params'->>'factor',id DESC"""
                ).fetchall()
            },
            "factors": registry() | custom.catalog(db),
            "recipes": db.execute(
                "SELECT * FROM quant_recipe WHERE kind NOT IN ('数据集','自定义特征') ORDER BY id DESC"
            ).fetchall(),
            "datasets": db.execute(
                """SELECT d.id,d.name,d.body,p.id preview_id,p.state preview_state,p.flagged
                FROM quant_recipe d LEFT JOIN LATERAL (
                  SELECT id,state,result->'preview_summary'->'flagged' flagged FROM quant_experiment
                  WHERE request->>'dataset'=d.id::text ORDER BY id DESC LIMIT 1
                ) p ON true WHERE d.kind='数据集' ORDER BY d.id DESC"""
            ).fetchall(),
            "jobs": mark_deletable(db, rows),
            "models": models,
            "base": BASE,
            "plans": db.execute("SELECT * FROM quant_plan ORDER BY name").fetchall(),
            "scenes": db.execute("SELECT * FROM quant_scene ORDER BY name").fetchall(),
        }

    @api.get("/universes")
    def universes(db: Connection = authenticated):
        """可选自选分组和本地已采集的成分名称。"""
        return {
            "groups": db.execute(
                "SELECT id AS value,name AS label FROM watchlist_group ORDER BY sort_order,id"
            ).fetchall(),
            "industry": [
                r["subject"]
                for r in db.execute(
                    "SELECT DISTINCT subject FROM public_ths_industry_members WHERE provider='ths' ORDER BY subject"
                )
            ],
            "concept": [
                r["subject"]
                for r in db.execute(
                    "SELECT DISTINCT subject FROM public_ths_concept_members WHERE provider='ths' ORDER BY subject"
                )
            ],
        }

    @api.post("/datasets", status_code=201)
    def dataset(body: Dataset, db: Connection = authenticated):
        """同名定义追加版本，既有实验保留完整输入。"""
        if body.end and body.end > cutoff(datetime.now(ZONE)):
            raise HTTPException(422, "invalid_input")
        if body.pool.fixed:
            body.pool = freeze_pool(db, body.pool)
        audit(db, "quant.dataset")
        return db.execute(
            "INSERT INTO quant_recipe(name,kind,body) VALUES(%s,'数据集',%s) RETURNING id",
            (body.name, Jsonb(body.model_dump(mode="json"))),
        ).fetchone()

    @api.post("/runs", status_code=202)
    def submit(body: Experiment, db: Connection = authenticated):
        if body.learning.batch is not None or (
            body.pool
            and body.kind not in ("factor", "diagnostic", "study", "monitor", "mine")
        ):
            raise HTTPException(422, "invalid_input")
        end = cutoff(datetime.now(ZONE))
        if (
            body.end
            and body.end > end
            or not known(body.factor)
            or (
                body.factor.startswith("dragon.")
                and (
                    body.kind != "factor"
                    or body.factor.startswith("dragon.F")
                    or body.days > 310
                    or body.event_factor is not None
                    or body.peer is not None
                )
            )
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
        if body.set_id is not None:
            if body.recipe is not None:
                raise HTTPException(422, "invalid_input")
            from .recipes import validate_set

            try:
                validate_set(db, body)
            except ValueError:
                raise HTTPException(422, "invalid_input") from None
        body.end = body.end or end
        if body.peer and (not known(body.peer) or body.peer.startswith("dragon.")):
            raise HTTPException(422, "invalid_input")
        if body.kind in ("strategy", "pick", "search"):
            freeze(db, body)
        elif body.recipe is not None and body.set_id is None:
            raise HTTPException(422, "invalid_input")
        rules = body.rules.model_copy(update={"automatic": False})
        if body.factor.startswith("dragon."):
            rules = rules.model_copy(
                update={"include_bj": body.event_market == "BJ", "amount": 0}
            )
        if body.event_factor or body.factor.startswith("dragon."):
            body.horizon = 2
            body.groups = 5
            body.preprocess = "原始"
        if body.event_factor and body.event_market == "BJ" and not rules.include_bj:
            raise HTTPException(422, "invalid_input")
        if body.kind in ("signal", "portfolio"):
            source = db.execute(
                """SELECT m.*,e.request FROM quant_model m JOIN quant_experiment e USING(id)
            WHERE m.id=%s AND m.parent IS NULL AND m.artifact->>'contract'='signal-v1'""",
                (body.version,),
            ).fetchone()
            if body.kind == "portfolio" and body.n_drop > rules.limit:
                raise HTTPException(422, "invalid_input")
            if not source or (body.kind == "signal" and not source["active"]):
                raise HTTPException(409, "quant_review")
            body.learning = Learning(**source["artifact"]["learning"])
            params = source["request"]["params"]
            body.days = params["days"]
            if body.kind == "portfolio":
                body.end = source["through"]
            rules = rules.model_copy(update=source["artifact"]["universe"])
        body.rules = rules
        data = {"params": body.model_dump(mode="json"), "rules": rules.model_dump()}
        if body.pool:
            data["pool"] = freeze_pool(db, body.pool).model_dump()
        if body.kind == "personal":
            parent = db.execute(
                """SELECT id,through,artifact FROM quant_model WHERE active AND parent IS NULL
                AND id=%s FOR SHARE""",
                (body.version,),
            ).fetchone()
            if (
                not body.symbol
                or not parent
                or parent["artifact"].get("features") != list(BASE)
                or contract(parent["artifact"])["horizon"] != 5
                or contract(parent["artifact"])["target"] != "excess"
            ):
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

    @api.delete("/runs/{job}")
    def remove(job: int, db: Connection = authenticated):
        """仅清理用户确认的单条失败记录。"""
        return delete_failed(db, job)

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
            if row["parent"] is None:
                db.execute(
                    """UPDATE quant_model SET active=false WHERE active AND
                (scope=%s OR parent IN (SELECT id FROM quant_model WHERE scope=%s))""",
                    (row["scope"], row["scope"]),
                )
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

    @api.post("/plans")
    def save_plan(
        body: Experiment, name: str, interval: int = 0, db: Connection = authenticated
    ):
        """显式保存可复用训练模板；零间隔关闭重训。"""
        if (
            body.learning.batch is not None
            or body.kind != "market"
            or not 0 < len(name.strip()) <= 48
            or not 0 <= interval <= 365
            or body.symbol
            or (interval and body.learning.segments)
        ):
            raise HTTPException(422, "invalid_input")
        day = cutoff(datetime.now(ZONE))
        db.execute(
            """INSERT INTO quant_plan(name,params,interval_days,next_run) VALUES(%s,%s,%s,%s)
        ON CONFLICT(name) DO UPDATE SET params=excluded.params,interval_days=excluded.interval_days,
        next_run=excluded.next_run,updated_at=now() WHERE quant_plan.params->'learning'->>'batch' IS NULL""",
            (
                name.strip(),
                Jsonb(body.model_dump(mode="json")),
                interval,
                day + timedelta(days=interval) if interval else None,
            ),
        )
        audit(db, "quant.plan")
        return {"saved": True}

    @api.post("/scenes")
    def bind(
        name: str,
        version: int,
        topk: int = 10,
        automatic: bool = False,
        db: Connection = authenticated,
    ):
        """绑定已审核系列和目标，配置只在研究区消费。"""
        row = db.execute(
            "SELECT * FROM quant_model WHERE active AND parent IS NULL AND id=%s FOR SHARE",
            (version,),
        ).fetchone()
        if (
            not row
            or row["artifact"].get("contract") != "signal-v1"
            or not 1 <= topk <= 500
            or not 0 < len(name.strip()) <= 48
        ):
            raise HTTPException(409, "quant_review")
        db.execute(
            """INSERT INTO quant_scene(name,scope,contract,topk,automatic) VALUES(%s,%s,%s,%s,%s)
        ON CONFLICT(name) DO UPDATE SET scope=excluded.scope,contract=excluded.contract,topk=excluded.topk,automatic=excluded.automatic,updated_at=now()""",
            (
                name.strip(),
                row["scope"],
                Jsonb(contract(row["artifact"])),
                topk,
                automatic,
            ),
        )
        audit(db, "quant.scene")
        return {"saved": True}

    @api.get("/scenes")
    def signals(name: str, db: Connection = authenticated):
        """只展示匹配当前版本和口径的最近成功截面，避免回退到旧模型。"""
        row = db.execute(
            """SELECT e.id,e.finished_at,e.result,s.topk FROM quant_scene s
        JOIN quant_model m ON s.scope=m.scope AND m.active
        JOIN quant_experiment e ON e.result->>'version'=m.id::text AND e.result->'contract'=s.contract
        WHERE s.name=%s AND e.state='done' AND e.request->'params'->>'kind'='signal'
        ORDER BY e.result->>'day' DESC,e.id DESC LIMIT 1""",
            (name,),
        ).fetchone()
        if not row:
            return None
        result = row["result"]
        result["values"] = dict(
            sorted(result["values"].items(), key=lambda item: -item[1]["total"])[
                : row["topk"]
            ]
        )
        return row

    return api

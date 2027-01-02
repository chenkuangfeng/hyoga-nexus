"""模型名称是版本系列的稳定标识。数据窗口与处理器只从已保存的数据集读取。"""

from datetime import datetime
from typing import Literal

from fastapi import HTTPException, Query
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..market.windows import ZONE, cutoff
from ..service import audit
from .configuration import Dataset, Experiment, Learning, ModelOptions
from .failed_runs import mark_deletable
from .preference import RUBRIC, prioritize
from .universe import freeze_pool


class Definition(BaseModel, extra="forbid"):
    """不接受可覆盖标签或分段的客户端训练快照。"""

    name: str = Field(pattern=r"^[\w-]{1,32}$")
    batch: ModelOptions
    algorithm: Literal["LightGBM", "Ridge", "CatBoost", "XGBoost"] = "LightGBM"
    interval: int = Field(0, ge=0, le=365)
    learning_rate: float = 0.1
    num_leaves: int = 31
    trees: int = 48
    depth: int = 4
    alpha: float = 1
    max_age: int = 0


def dataset(db, version):
    """只读数据集定义，排除同一版本库中的策略和组合。"""
    row = db.execute(
        "SELECT body FROM quant_recipe WHERE id=%s AND kind='数据集'", (version,)
    ).fetchone()
    if not row:
        raise HTTPException(404, "quant_missing")
    return Dataset(**row["body"])


def resolve(db, definition):
    """展开不可变数据集，拒绝无范围的指定选项与固定样本的周期重训。"""
    batch = definition.batch
    data = dataset(db, batch.dataset_id)
    if definition.interval and (data.end or data.learning.segments):
        raise ValueError("定期训练需要滚动数据集和最新收盘日")
    learning = Learning(
        series=definition.name,
        **data.learning.model_dump(),
        batch={**batch.model_dump(), "pool": data.pool},
        **definition.model_dump(exclude={"name", "interval", "batch"}),
    )
    return Experiment(
        kind="market",
        learning=learning,
        days=data.days,
        end=data.end,
        rules=data.rules.model_dump(),
    )


def enqueue(db, plan, day):
    """每次执行重新解析自选股，历史任务不读取最新自选清单。"""
    spec = Experiment(**plan["params"])
    spec.end = spec.end or day
    batch = spec.learning.batch
    batch.pool = freeze_pool(db, batch.pool)
    body = spec.model_dump(mode="json")
    return db.execute(
        "INSERT INTO quant_experiment(request) VALUES(%s) RETURNING id",
        (Jsonb({"params": body, "rules": body["rules"], "plan": plan["name"]}),),
    ).fetchone()


def register(api, authenticated):
    """保存模型与入队共用单次请求事务，名称冲突不得隐式覆盖。"""

    @api.get("/definitions")
    def list_models(
        db: Connection = authenticated, max_drawdown: int = Query(20, ge=1, le=100)
    ):
        """按模型聚合历史版本，不受全局任务页最近百条的限制。"""
        return {
            "items": db.execute(
                "SELECT * FROM quant_plan WHERE params->'learning'->>'batch' IS NOT NULL ORDER BY updated_at DESC"
            ).fetchall(),
            "rubric": RUBRIC,
            "runs": mark_deletable(
                db,
                prioritize(
                    db.execute("""SELECT e.id,e.state,jsonb_build_object('params',jsonb_build_object(
          'kind','market','end',e.request->'params'->'end','learning',jsonb_build_object(
          'series',e.request->'params'->'learning'->'series','algorithm',e.request->'params'->'learning'->'algorithm',
          'batch',(e.request->'params'->'learning'->'batch')-'values'-'pool'))) request,
          e.error,e.created_at,e.finished_at,m.id model_id,m.active,live.id live_id,
          e.result->'progress' progress,e.result->'completed' completed,e.result->'passed' passed,
          e.result->'rank_ic' rank_ic,e.result->'icir' icir,e.result->'accuracy' accuracy,e.result->'mae' mae,
          e.result#>'{evaluation,periods}' periods,e.result#>'{evaluation,portfolio,monthly}' months,
          e.result#>'{evaluation,portfolio,blocked}' blocked,
          jsonb_array_length(e.result#>'{evaluation,portfolio,curve}') trade_days,
          e.result#>>'{evaluation,identity}' evaluation_id,
          e.request#>>'{params,learning,target}' target,e.result#>'{evaluation,auc}' auc,
          e.result#>'{evaluation,brier}' brier,e.result#>'{evaluation,multi_brier}' multi_brier,
          e.result#>'{evaluation,mae_skill}' mae_skill,e.result#>'{evaluation,hit_rate}' hit_rate,
          e.result#>'{evaluation,ic}' ic,e.result#>'{evaluation,icir}' pearson_ir,
          e.result#>'{evaluation,positive}' positive,e.result#>'{evaluation,baskets,1,win}' top10,
          e.result#>'{evaluation,portfolio,annual}' annual,e.result#>'{evaluation,portfolio,annual_excess}' annual_excess,
          e.result#>'{evaluation,portfolio,turnover}' turnover,
          e.result#>'{evaluation,portfolio,drawdown}' drawdown,e.result#>'{evaluation,portfolio,sharpe}' sharpe,
          e.result->'seconds' seconds,e.result->>'fingerprint' fingerprint,jsonb_array_length(e.result->'groups') total
          FROM quant_experiment e LEFT JOIN quant_model m USING(id)
          LEFT JOIN quant_model live ON live.active AND live.scope=m.scope
          WHERE e.request->'params'->>'kind'='market' AND e.request->'params'->'learning'->>'batch' IS NOT NULL ORDER BY e.id DESC""").fetchall(),
                    max_drawdown / 100,
                ),
            ),
        }

    @api.post("/definitions")
    def save(
        body: Definition,
        edit: bool = False,
        train: bool = False,
        db: Connection = authenticated,
    ):
        try:
            spec = resolve(db, body)
        except ValueError:
            raise HTTPException(422, "invalid_input") from None
        params = spec.model_dump(mode="json")
        day = cutoff(datetime.now(ZONE))
        due = day if body.interval else None
        if edit:
            row = db.execute(
                """UPDATE quant_plan SET params=%s, interval_days=%s,next_run=%s,updated_at=now()
            WHERE name=%s AND params->'learning'->>'batch' IS NOT NULL RETURNING *""",
                (Jsonb(params), body.interval, due, body.name),
            ).fetchone()
        else:
            row = db.execute(
                """INSERT INTO quant_plan(params,interval_days,next_run,name) VALUES(%s,%s,%s,%s)
            ON CONFLICT DO NOTHING RETURNING *""",
                (Jsonb(params), body.interval, due, body.name),
            ).fetchone()
        if not row:
            raise HTTPException(409, "invalid_input")
        audit(db, "quant.definition")
        return enqueue(db, row, day) if train else {"saved": True}

    @api.post("/definitions/{name}/train", status_code=202)
    def train_model(name: str, db: Connection = authenticated):
        plan = db.execute(
            "SELECT * FROM quant_plan WHERE name=%s AND params->'learning'->>'batch' IS NOT NULL FOR SHARE",
            (name,),
        ).fetchone()
        if not plan:
            raise HTTPException(404, "quant_missing")
        audit(db, "quant.train")
        return enqueue(db, plan, cutoff(datetime.now(ZONE)))

    @api.post("/models/{model_id}/replay")
    def verify(model_id: int, db: Connection = authenticated):
        """用户按需验证冻结输入，不启动新的检查或发布任务。"""
        from ..selection.store import Gap
        from .snapshots import replay

        row = db.execute(
            "SELECT * FROM quant_model WHERE id=%s", (model_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "quant_missing")
        try:
            return replay(db, row)
        except Gap as exc:
            raise HTTPException(409, str(exc)) from exc

    @api.get("/datasets/{version}/coverage")
    def coverage(version: int, db: Connection = authenticated):
        """即使预览失败也可查看依赖。仅提取本版本最近预览的输入统计。"""
        from .coverage import acquisition, dependencies

        data = dataset(db, version)
        latest = db.execute(
            """SELECT id,state,error,result->'inputs' AS inputs,result->>'start' AS start_day,
               result->>'end' AS end_day,result->'observations' AS total
               FROM quant_experiment WHERE request->>'dataset'=%s ORDER BY id DESC LIMIT 1""",
            (str(version),),
        ).fetchone()
        return {
            "sources": dependencies(data.learning),
            "latest": latest,
            "plan": acquisition(db, data),
        }

    @api.post("/datasets/{version}/preview", status_code=202)
    def preview(version: int, db: Connection = authenticated):
        data = dataset(db, version)
        spec = Experiment(
            kind="diagnostic",
            learning=data.learning.model_dump(),
            rules=data.rules.model_dump(),
            days=data.days,
            end=data.end or cutoff(datetime.now(ZONE)),
        )
        params = spec.model_dump(mode="json")
        audit(db, "quant.preview")
        return db.execute(
            "INSERT INTO quant_experiment(request) VALUES(%s) RETURNING id",
            (
                Jsonb(
                    {
                        "params": params,
                        "rules": params["rules"],
                        "dataset": version,
                        "pool": freeze_pool(db, data.pool).model_dump(),
                    }
                ),
            ),
        ).fetchone()

    @api.post("/runs/{job}/retry", status_code=202)
    def retry(job: int, groups: list[str], db: Connection = authenticated):
        """补训复用原快照，未选择的组从该版本继承，禁止混合不同样本区间。"""
        row = db.execute(
            """SELECT request,result FROM quant_experiment WHERE id=%s AND state='done' AND request->'params'->>'kind'='market' FOR SHARE""",
            (job,),
        ).fetchone()
        if (
            not row
            or not groups
            or not set(groups) <= {g["key"] for g in row["result"].get("groups", [])}
        ):
            raise HTTPException(422, "invalid_input")
        audit(db, "quant.retry")
        return db.execute(
            "INSERT INTO quant_experiment(request) VALUES(%s) RETURNING id",
            (Jsonb({**row["request"], "retry": job, "groups": groups}),),
        ).fetchone()

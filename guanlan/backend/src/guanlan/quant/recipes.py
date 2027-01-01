"""版本库和策略任务的提交边界。"""

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from ..service import audit
from .configuration import Experiment, Recipe, Rules


def freeze(db, body):
    """服务端从版本库展开快照，拒绝客户端替换模型或市场范围。"""
    row = db.execute(
        "SELECT body FROM quant_recipe WHERE id=%s AND kind NOT IN ('因子组合','数据集','自定义特征')",
        (body.recipe_id,),
    ).fetchone()
    if not row:
        raise HTTPException(404, "quant_missing")
    spec = Recipe(**row["body"])
    if (body.kind == "search") != bool(body.execution.search) or (
        body.execution.start and body.execution.start >= body.end
    ):
        raise HTTPException(422, "invalid_input")
    if spec.cadence != "按交易日" and (
        "interval" in body.execution.search or "interval" in body.execution.overrides
    ):
        raise HTTPException(422, "invalid_input")
    try:
        body.recipe = Recipe(**{**spec.model_dump(), **body.execution.overrides})
    except ValueError:
        raise HTTPException(422, "invalid_input") from None
    body.rules = Rules(
        include_bj=spec.include_bj, amount=spec.amount, limit=body.recipe.topk
    )


def validate_set(db, body: Experiment) -> None:
    """任务只可关联列和顺序完全一致的组合版本，原始分析不代替加权策略回测。"""
    row = db.execute(
        "SELECT body FROM quant_recipe WHERE id=%s AND kind='因子组合'", (body.set_id,)
    ).fetchone()
    if (
        body.kind not in {"study", "mine", "monitor", "diagnostic"}
        or not row
        or row["body"]["features"] != body.learning.features
    ):
        raise ValueError("分析列与组合版本不匹配")
    body.recipe = Recipe(**row["body"])


def register(api, authenticated):
    """只新增版本，订阅开关单独管理。"""
    from psycopg import Connection

    @api.get("/sets/{version}/runs")
    def history(version: int, db: Connection = authenticated):
        """按冻结版本查找任务，避免全局最近一百条记录挤掉历史分析。"""
        from .failed_runs import mark_deletable

        rows = db.execute(
            """SELECT id,state,created_at,request,error FROM quant_experiment
            WHERE request->'params'->>'set_id'=%s ORDER BY id DESC""",
            (str(version),),
        ).fetchall()

        return mark_deletable(db, rows)

    @api.post("/recipes")
    def save(body: Recipe, db: Connection = authenticated):
        for w in body.weights:
            if (
                w.field.startswith("#")
                and not db.execute(
                    "SELECT id FROM quant_model WHERE id=%s AND parent IS NULL",
                    (int(w.field[1:]),),
                ).fetchone()
            ):
                raise HTTPException(422, "invalid_input")
        audit(db, "quant.recipe")
        return db.execute(
            "INSERT INTO quant_recipe(name,kind,body) VALUES(%s,%s,%s) RETURNING id",
            (body.name, body.kind, Jsonb(body.model_dump())),
        ).fetchone()

    @api.post("/recipes/{version}/subscribe")
    def subscribe(version: int, enabled: bool, db: Connection = authenticated):
        row = db.execute(
            "UPDATE quant_recipe SET automatic=%s WHERE id=%s AND kind NOT IN ('因子组合','数据集','自定义特征') RETURNING id",
            (enabled, version),
        ).fetchone()
        if not row:
            raise HTTPException(404, "quant_missing")
        audit(db, "quant.subscribe")
        return row


def schedule_picks(db, day):
    """按版本和截止日去重，失败任务允许手动重跑。"""
    for row in db.execute("SELECT id FROM quant_recipe WHERE automatic").fetchall():
        body = Experiment(kind="pick", recipe_id=row["id"], end=day, days=300)
        freeze(db, body)
        markets = ["SH", "SZ"] + (["BJ"] if body.rules.include_bj else [])
        if db.execute(
            "SELECT count(DISTINCT market) n FROM trade_calendar WHERE business_date=%s AND market=ANY(%s) AND is_open",
            (day, markets),
        ).fetchone()["n"] != len(markets):
            continue
        db.execute(
            "INSERT INTO quant_experiment(request) VALUES(%s) ON CONFLICT DO NOTHING",
            (
                Jsonb(
                    {
                        "auto_pick": True,
                        "params": body.model_dump(mode="json"),
                        "rules": body.rules.model_dump(),
                    }
                ),
            ),
        )

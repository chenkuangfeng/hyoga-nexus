"""Nexus 调用的独立研究端点，仅暴露公式、摘要和受限的研究写入。"""

from datetime import date, datetime
from typing import Literal

from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ToolAnnotations
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from .. import service
from ..market.windows import ZONE, cutoff
from .configuration import Experiment, Learning
from .custom import Custom, catalog, preview, save_definition
from .factors import registry
from .recipes import validate_set
from .strategy import Recipe, Weight


class PortfolioDraft(BaseModel, extra="forbid"):
    """限制智能体只能提交通用特征模板，不能传入策略或自动订阅字段。"""

    name: str = Field(min_length=1, max_length=48)
    scenario: str = Field(min_length=1, max_length=120, pattern=r"\S")
    features: list[str] = Field(min_length=1, max_length=360)
    weights: list[Weight] = Field(default_factory=list, max_length=60)


class Draft(BaseModel, extra="forbid"):
    """模板仅接受固定占位符，逐个实例仍通过 Custom 的字段与 AST 白名单。"""

    code: str = Field(max_length=16)
    formula: str = Field(max_length=176)
    description: str = Field(max_length=96)
    windows: list[int] = Field(default_factory=list, max_length=12)

    def expand(self):
        values = self.model_dump(exclude={"windows"})
        if not self.windows:
            return preview(Custom(**values))
        if "{n}" not in self.formula or any(n < 1 or n > 60 for n in self.windows):
            raise ValueError("请输入含 {n} 的窗口公式和 1 至 60 的周期")
        candidates = []
        for n in dict.fromkeys(self.windows):
            definition = Custom(
                code=f"{self.code}{n}",
                formula=self.formula.replace("{n}", str(n)),
                description=self.description.replace("{n}", str(n)),
            )
            candidates.append(
                {"candidate": definition.model_dump(), **preview(definition)}
            )
        return {"synthetic": True, "candidates": candidates}


class Study(BaseModel, extra="forbid"):
    """唯一请求号对应同一份研究参数，禁止通过研究工具执行交易或发布模型。"""

    set_id: int | None = Field(None, gt=0)
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    features: list[str] = Field(min_length=1, max_length=12)
    mode: Literal["study", "mine", "monitor", "diagnostic"] = "study"
    days: int = Field(300, ge=85, le=756)
    horizon: int = Field(5, ge=1, le=60)
    end: date | None = None


def enqueue(db, owner, spec: Study):
    """同令牌重试幂等；服务端独立冻结截止日并阻止队列洪泛。"""
    now = cutoff(datetime.now(ZONE))
    if spec.end and spec.end > now:
        raise ValueError("截止日不可晚于已收盘日期")
    params = spec.model_dump(
        mode="json", exclude={"set_id"} if spec.set_id is None else set()
    )
    db.execute("SELECT pg_advisory_xact_lock(7349183)")
    old = db.execute(
        "SELECT job,parameters FROM quant_agent_job WHERE owner_digest=%s AND request_id=%s",
        (owner, spec.request_id),
    ).fetchone()
    if old:
        if old["parameters"] != params:
            raise ValueError("请求编号冲突，请更换请求编号")
        return {"id": old["job"], "reused": True}
    if (
        db.execute(
            "SELECT count(*) n FROM quant_agent_job a JOIN quant_experiment e ON e.id=a.job WHERE owner_digest=%s AND e.state IN ('queued','running')",
            (owner,),
        ).fetchone()["n"]
        >= 4
    ):
        raise ValueError("已有四个待完成研究任务")
    body = Experiment(
        kind=spec.mode,
        set_id=spec.set_id,
        learning=Learning(
            features=spec.features,
            horizon=spec.horizon if spec.mode == "diagnostic" else 5,
        ),
        days=spec.days,
        end=spec.end or now,
        horizon=spec.horizon,
    )
    if spec.set_id is not None:
        validate_set(db, body)
    request = {
        "origin": "nexus",
        "params": body.model_dump(mode="json"),
        "rules": body.rules.model_dump(),
    }
    job = db.execute(
        "INSERT INTO quant_experiment(request) VALUES(%s) RETURNING id",
        (Jsonb(request),),
    ).fetchone()["id"]
    db.execute(
        "INSERT INTO quant_agent_job VALUES(%s,%s,%s,%s)",
        (owner, spec.request_id, job, Jsonb(params)),
    )
    service.audit(db, "quant.agent.submit")
    return {"id": job, "reused": False, "end": str(body.end)}


def server(cfg):
    """独立传输路径，每次工具执行前复核令牌，浏览器和探针不能调用。"""
    mcp = FastMCP(
        "guanlan-quant",
        streamable_http_path="/mcp/quant",
        stateless_http=True,
        json_response=True,
    )

    def owner(ctx, db):
        token = ctx.request_context.request.headers.get(
            "authorization", ""
        ).removeprefix("Bearer ")
        if not service.authorized(db, token, "quant"):
            raise ValueError("研究令牌无效")
        return service.digest(token)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def factor_catalog(
        ctx: Context, query: str = "", offset: int = 0
    ) -> dict[str, object]:
        """搜索通用因子的编号、公式与说明，返回可用字段，按 offset 分页。"""
        with cfg.db() as db:
            owner(ctx, db)
            items = registry() | catalog(db)
        from .custom import FIELDS, ROLLING

        rows = [
            {"key": k, **v}
            for k, v in items.items()
            if not k.startswith("dragon.")
            and query.casefold() in (k + " " + str(v)).casefold()
        ]
        start = max(0, offset)
        return {
            "fields": sorted(FIELDS),
            "operators": sorted(ROLLING | {"abs", "log", "cs_rank"}),
            "total": len(rows),
            "items": rows[start : start + 20],
        }

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def preview_factor(ctx: Context, candidate: Draft) -> dict[str, object]:
        """校验并预览，不保存。可用 {n} 和 windows 批量展开 1～60 日窗口，编号自动追加天数。"""
        with cfg.db() as db:
            owner(ctx, db)
        return candidate.expand()

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    def research_factors(ctx: Context, study: Study) -> dict[str, object]:
        """提交本地研究任务。study 为对比，mine 为候选消融，monitor 为近期监控，diagnostic 检查相关性和缺失。"""
        with cfg.db() as db:
            return enqueue(db, owner(ctx, db), study)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def factor_result(ctx: Context, job_id: int) -> dict[str, object]:
        """查询当前凭据提交的研究摘要。未完成时只返回任务状态。"""
        with cfg.db() as db:
            row = db.execute(
                """SELECT e.id,e.state,e.error,e.result,a.parameters,e.request->'params'->>'end' AS as_of
             FROM quant_agent_job a JOIN quant_experiment e ON a.job=e.id
             WHERE a.owner_digest=%s AND a.job=%s""",
                (owner(ctx, db), job_id),
            ).fetchone()
            if not row:
                raise ValueError("无可访问的研究任务")
            if row["parameters"]["mode"] == "diagnostic" and row["result"]:
                # 仅传回汇总和相关系数，不暴露末三行逐股观测或证券标识。
                summary = row["result"]
                row["result"] = {
                    k: summary[k] for k in ("start", "end", "sample", "matrix")
                }
                row["result"]["rows"] = [
                    {k: v for k, v in r.items() if k != "preview"}
                    for r in summary["rows"]
                ]
            return row

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    def create_factor(ctx: Context, candidate: Custom) -> dict[str, object]:
        """用户明确要求创建时将候选保存至因子中心，同编号同内容重试返回原版本。"""
        with cfg.db() as db:
            owner(ctx, db)
            result = preview(candidate)
            return {
                "key": result["key"],
                "id": save_definition(db, candidate, retry=True),
                "saved": True,
            }

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    def create_factor_set(ctx: Context, candidate: PortfolioDraft) -> dict[str, object]:
        """明确授权后保存有序因子组合。可指定非零权重，未指定项在策略中默认 1。返回 set_id。"""
        with cfg.db() as db:
            owner(ctx, db)
            spec = Recipe(kind="因子组合", **candidate.model_dump())
            available = registry() | catalog(db)
            if any(key not in available for key in spec.features):
                raise ValueError("请先保存未注册的自定义因子")
            body = Jsonb(spec.model_dump())
            db.execute("SELECT pg_advisory_xact_lock(7349184)")
            existing = db.execute(
                "SELECT id FROM quant_recipe WHERE kind='因子组合' AND body=%s ORDER BY id DESC LIMIT 1",
                (body,),
            ).fetchone()
            if existing:
                return {"set_id": existing["id"], "reused": True}
            row = db.execute(
                "INSERT INTO quant_recipe(name,kind,body) VALUES(%s,'因子组合',%s) RETURNING id",
                (spec.name, body),
            ).fetchone()
            service.audit(db, "quant.agent.create_set")
            return {"set_id": row["id"], "reused": False}

    return mcp

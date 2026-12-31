"""工作台会话限定的来源管理与质量检查接口。"""

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Response
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..collection import licensed, tushare
from ..collection.catalog import FEEDS
from ..market.windows import ZONE
from ..service import audit
from ..watchlist import SymbolStr
from . import documents, fundamentals, probes, quality, technicals, valuation

VersionId = Annotated[int, Path(gt=0, lt=2**63)]


class DocumentGrant(BaseModel, extra="forbid"):
    """仅接受服务端签发的单篇索引摘要。"""

    token: str = Field(pattern=r"^[a-f0-9]{64}$")


class Options(BaseModel, extra="forbid"):
    """提交完整的停用来源列表。"""

    disabled: list[str]


def router(authenticated, cfg):
    """共享工作台身份、写请求校验和事务范围。"""
    api = APIRouter(prefix="/api/v1/research")

    @api.get("/interactions/{symbol}")
    def questions(symbol: SymbolStr, as_of: date, db: Connection = authenticated):
        return documents.interactions(db, symbol, as_of)

    @api.get("/documents/{symbol}")
    def library(symbol: SymbolStr, db: Connection = authenticated):
        return {
            "candidates": documents.candidates(db, symbol),
            "versions": documents.versions(db, symbol),
        }

    @api.post("/documents/{symbol}")
    def acquire(
        symbol: SymbolStr, grant: DocumentGrant, db: Connection = authenticated
    ):
        return documents.collect(db, symbol, grant.token)

    @api.get("/documents/{symbol}/search")
    def evidence(
        symbol: SymbolStr,
        as_of: date,
        q: str = Query(min_length=1, max_length=100),
        version: int | None = Query(None, gt=0, lt=2**63),
        db: Connection = authenticated,
    ):
        return documents.search(db, symbol, as_of, q, version)

    @api.get("/documents/{symbol}/{version}")
    def original(symbol: SymbolStr, version: VersionId, db: Connection = authenticated):
        return Response(
            documents.original(db, symbol, version),
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{symbol}-{version}.pdf"',
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "sandbox",
            },
        )

    @api.delete("/documents/{symbol}/{version}")
    def revoke(symbol: SymbolStr, version: VersionId, db: Connection = authenticated):
        documents.revoke(db, symbol, version)
        return {"ok": True}

    @api.post("/valuation/{symbol}")
    def evaluate(
        symbol: SymbolStr, data: valuation.Request, db: Connection = authenticated
    ):
        return valuation.evaluate(db, symbol, data)

    @api.get("/valuation/{symbol}")
    def saved(symbol: SymbolStr, db: Connection = authenticated):
        return valuation.history(db, symbol)

    @api.get("/valuation/{symbol}/{version}")
    def replay(symbol: SymbolStr, version: VersionId, db: Connection = authenticated):
        return valuation.replay(db, symbol, version)

    @api.get("/technicals/{symbol}")
    def daily_technicals(
        symbol: SymbolStr, as_of: date, db: Connection = authenticated
    ):
        """单股日 K 本地分析，禁止未来截止日。"""
        if as_of > datetime.now(ZONE).date():
            raise HTTPException(422, "invalid_input")
        return technicals.snapshot(db, symbol, as_of)

    @api.get("/fundamentals/{symbol}")
    def snapshot(
        symbol: SymbolStr,
        as_of: date,
        report_period: date | None = None,
        db: Connection = authenticated,
    ):
        """按上海日终查询本地基本面，拒绝未来日期。"""
        if as_of > datetime.now(ZONE).date() or (
            report_period and report_period > as_of
        ):
            raise HTTPException(422, "invalid_input")
        return fundamentals.snapshot(db, symbol, as_of, report_period)

    @api.get("")
    def dashboard(db: Connection = authenticated):
        view = {
            "options": db.execute("SELECT options FROM collection_sources").fetchone()[
                "options"
            ],
        }
        configured = {r["name"] for r in db.execute("SELECT name FROM provider_secret")}
        view["licensed"] = {
            name: {"configured": name in configured, "can_save": bool(cfg.master_key)}
            for name in licensed.NAMES
        }
        view["health"] = health(db)
        return view

    @api.post("/probe/{provider}")
    def probe(provider: str, db: Connection = authenticated):
        audit(db, "research_probe")
        return probes.probe(db, provider, cfg)

    @api.put("/options")
    def options(data: Options, db: Connection = authenticated):
        if set(data.disabled) - set(FEEDS):
            raise HTTPException(422, "invalid_input")
        db.execute(
            "UPDATE collection_sources SET options=%s", (Jsonb(data.model_dump()),)
        )
        audit(db, "research_options")
        return data

    @api.get("/quality.csv")
    def quality_export(db: Connection = authenticated):
        return Response(
            quality.export(db),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=quality.csv"},
        )

    return api


def health(db):
    """按供应商合并共享冷却和近期实际请求，未尝试不能算通过。"""
    status = {name: {"attempts": 0, "failed": 0, "last": None} for name in FEEDS}
    for job in db.execute(
        "SELECT finished_at,result FROM job WHERE finished_at IS NOT NULL ORDER BY finished_at DESC LIMIT 100"
    ):
        for item in reversed(job["result"] or []):
            for attempt in reversed(item.get("attempts", [])):
                key = attempt["provider"]
                row = status.get("tencent" if key == "tencent_web" else key)
                if row is not None:
                    row["attempts"] += 1
                    row["failed"] += int(bool(attempt.get("error")))
                    if not row["last"]:
                        row["last"] = {
                            "at": job["finished_at"],
                            "error": attempt.get("error"),
                        }
    for item in db.execute("SELECT * FROM source_cooldown WHERE retry_at>now()"):
        if item["vendor"] in status:
            status[item["vendor"]]["retry_at"] = item["retry_at"]
        elif item["vendor"].startswith("tushare_pro:"):
            api = item["vendor"].split(":", 1)[1]
            if api in tushare.APIS.values() or api == "hk_daily":
                status["tushare_pro"].setdefault("cooldowns", {})[api] = item["retry_at"]
    for item in db.execute("SELECT * FROM research_probe"):
        if item["provider"] in status:
            status[item["provider"]]["probe"] = {
                **item["result"],
                "at": item["checked_at"],
            }
    return status

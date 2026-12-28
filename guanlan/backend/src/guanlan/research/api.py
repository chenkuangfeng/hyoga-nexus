"""工作台会话限定的来源管理与质量检查接口。"""

from datetime import date, datetime

from fastapi import APIRouter, HTTPException, Response
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from ..collection import licensed
from ..collection.catalog import FEEDS
from ..market.windows import ZONE
from ..service import audit
from ..watchlist import SymbolStr
from . import fundamentals, probes, quality


class Options(BaseModel, extra="forbid"):
    """提交完整的停用来源列表。"""

    disabled: list[str]


def router(authenticated, cfg):
    """共享工作台身份、写请求校验和事务范围。"""
    api = APIRouter(prefix="/api/v1/research")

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
    for item in db.execute("SELECT * FROM research_probe"):
        if item["provider"] in status:
            status[item["provider"]]["probe"] = {
                **item["result"],
                "at": item["checked_at"],
            }
    return status

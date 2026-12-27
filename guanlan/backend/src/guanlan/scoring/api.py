"""个人工作台技术评分接口，复用登录会话和写请求保护。"""

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..market.windows import ZONE, cutoff
from ..service import audit
from ..watchlist import SymbolStr
from .config import Rules
from .query import Run, Search, ranked, search, unpack
from .store import calculate, version_row


class Publish(BaseModel, extra="forbid"):
    """新建不可覆盖的规则版本。"""

    version: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    config: Rules
    activate: bool = False


def _version(db, version):
    row = version_row(db, version)
    if not row:
        raise HTTPException(404, "score_version_missing")
    return row["version"], Rules.model_validate(row["config"])


def _end(day):
    latest = cutoff(datetime.now(ZONE))
    if day and day > latest:
        raise HTTPException(422, "score_day_not_closed")
    return day or latest


def router(authenticated):
    """挂载批量计算、查询、历史和版本配置端点。"""
    api = APIRouter(prefix="/api/v1/scores")

    @api.get("/rules")
    def versions(db: Connection = authenticated):
        return db.execute(
            "SELECT * FROM score_rule ORDER BY active DESC,created_at DESC"
        ).fetchall()

    @api.post("/rules", status_code=201)
    def publish(data: Publish, db: Connection = authenticated):
        db.execute("LOCK TABLE score_rule IN SHARE ROW EXCLUSIVE MODE")
        if data.activate:
            db.execute("UPDATE score_rule SET active=false WHERE active")
        if not db.execute(
            """INSERT INTO score_rule(version,config,active) VALUES (%s,%s,%s)
             ON CONFLICT(version) DO NOTHING""",
            (data.version, Jsonb(data.config.model_dump(mode="json")), data.activate),
        ).rowcount:
            raise HTTPException(409, "score_version_exists")
        audit(db, "score_rule_created")
        return {"version": data.version, "active": data.activate}

    @api.post("/rules/{version}/activate")
    def activate(version: str, db: Connection = authenticated):
        db.execute("LOCK TABLE score_rule IN SHARE ROW EXCLUSIVE MODE")
        _version(db, version)
        db.execute("UPDATE score_rule SET active=false WHERE active")
        db.execute("UPDATE score_rule SET active=true WHERE version=%s", (version,))
        audit(db, "score_rule_activated")
        return {"active": version}

    @api.post("/run")
    def run(data: Run, db: Connection = authenticated):
        version, rules = _version(db, data.ruleVersion)
        end = _end(data.tradeDate)
        try:
            result = calculate(db, version, rules, end, data.symbols, data.rebuild)
        except ValueError as exc:
            if str(exc) != "outside_watchlist":
                raise
            raise HTTPException(403, "outside_watchlist") from exc
        if result.get("busy"):
            raise HTTPException(409, "score_busy")
        audit(db, "technical_scores_run")
        return result | search(
            db,
            version,
            rules,
            Search(
                symbols=data.symbols,
                tradeDate=data.tradeDate,
                limit=10000,
                details=data.details,
            ),
            end,
        )

    @api.post("/query")
    def query(data: Search, db: Connection = authenticated):
        version, rules = _version(db, data.ruleVersion)
        return search(db, version, rules, data, _end(data.tradeDate))

    @api.get("/history/{symbol}")
    def history(
        symbol: SymbolStr,
        tradeDate: date | None = None,
        ruleVersion: str | None = None,
        limit: Annotated[int, Query(ge=1, le=1000)] = 90,
        db: Connection = authenticated,
    ):
        version, _ = _version(db, ruleVersion)
        end = _end(tradeDate)
        if (
            db.execute(
                "SELECT 1 FROM watchlist_item WHERE symbol=%s", (symbol,)
            ).fetchone()
            is None
        ):
            raise HTTPException(404, "not_in_watchlist")
        first = db.facts(
            "technical_score",
            """SELECT min(day) AS day FROM (SELECT day FROM technical_score
           WHERE symbol=%s AND version=%s AND day<=%s ORDER BY day DESC LIMIT %s) t""",
            (symbol, version, end, limit),
            symbols=[symbol],
            hi=end,
        ).fetchone()["day"]
        rows = ranked(db, version, first, end, [symbol]) if first else []
        return {"ruleVersion": version, "items": [unpack(row, version) for row in rows]}

    return api

"""只接受个人工作台会话，条件筛选不触发采集或写入行情。"""

from fastapi import APIRouter, HTTPException, Path
from psycopg import Connection
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..service import audit
from ..watchlist import SymbolStr, WatchlistAddRequest, add_items, list_groups
from .catalog import METRICS, Name, Screen
from .engine import board_members, run


class Strategy(BaseModel, extra="forbid"):
    """仅保存策略名称、置顶标记和参数。"""

    name: Name
    pinned: bool = False
    spec: Screen


class AddMembers(BaseModel, extra="forbid"):
    """默认要求股票仍在自选中，全市场模式允许从本地名录添加。"""

    universe: bool = False
    group_id: int = Field(gt=0, le=2**63 - 1)
    symbols: list[SymbolStr] = Field(min_length=1, max_length=10000)


def router(authenticated):
    """通过宿主会话依赖共享请求事务与写保护。"""
    api = APIRouter(prefix="/api/v1/screening")

    @api.get("")
    def catalog(db: Connection = authenticated):
        return {
            "groups": list_groups(db),
            "boards": sorted(board_members(db)),
            "metrics": [
                {
                    "key": k,
                    "label": m.label,
                    "category": m.category,
                    "unit": m.unit,
                    "daily": m.daily,
                }
                for k, m in METRICS.items()
            ],
            "strategies": db.execute(
                "SELECT * FROM screen_strategy ORDER BY pinned DESC,updated_at DESC,id DESC"
            ).fetchall(),
        }

    @api.post("/run")
    def screen(spec: Screen, db: Connection = authenticated):
        return run(db, spec)

    @api.post("/members")
    def append(data: AddMembers, db: Connection = authenticated):
        if not db.execute(
            "SELECT id FROM watchlist_group WHERE id=%s FOR KEY SHARE", (data.group_id,)
        ).fetchone():
            raise HTTPException(409, "screen_scope_changed")
        symbols = set(data.symbols)
        rows = db.execute(
            "SELECT symbol FROM watchlist_item WHERE symbol=ANY(%s) FOR KEY SHARE",
            (sorted(symbols),),
        ).fetchall()
        if data.universe:
            missing = sorted(symbols - {r["symbol"] for r in rows})
            if missing and db.execute(
                "SELECT count(*) AS n FROM a_share WHERE symbol=ANY(%s)", (missing,)
            ).fetchone()["n"] != len(missing):
                raise HTTPException(409, "screen_scope_changed")
            for i in range(0, len(missing), 500):
                add_items(db, WatchlistAddRequest(symbols=missing[i : i + 500]))
        elif len(rows) != len(symbols):
            raise HTTPException(409, "screen_scope_changed")
        count = db.execute(
            """INSERT INTO watchlist_item_group(symbol,group_id)
           SELECT unnest(%s::text[]),%s ON CONFLICT DO NOTHING""",
            (sorted(symbols), data.group_id),
        ).rowcount
        audit(db, "screen_group_added")
        return {"added": count}

    @api.post("/strategies", status_code=201)
    def create(data: Strategy, db: Connection = authenticated):
        try:
            row = db.execute(
                "INSERT INTO screen_strategy(name,pinned,spec) VALUES(%s,%s,%s) RETURNING *",
                (data.name, data.pinned, Jsonb(data.spec.model_dump())),
            ).fetchone()
        except UniqueViolation as exc:
            raise HTTPException(409, "screen_duplicate") from exc
        audit(db, "screen_created")
        return row

    @api.put("/strategies/{identifier}")
    def update(
        data: Strategy,
        identifier: int = Path(gt=0, le=2**63 - 1),
        db: Connection = authenticated,
    ):
        try:
            row = db.execute(
                "UPDATE screen_strategy SET name=%s,pinned=%s,spec=%s,updated_at=now() WHERE id=%s RETURNING *",
                (data.name, data.pinned, Jsonb(data.spec.model_dump()), identifier),
            ).fetchone()
        except UniqueViolation as exc:
            raise HTTPException(409, "screen_duplicate") from exc
        if not row:
            raise HTTPException(404, "not_found")
        audit(db, "screen_updated")
        return row

    @api.delete("/strategies/{identifier}")
    def remove(
        identifier: int = Path(gt=0, le=2**63 - 1), db: Connection = authenticated
    ):
        if not db.execute(
            "DELETE FROM screen_strategy WHERE id=%s", (identifier,)
        ).rowcount:
            raise HTTPException(404, "not_found")
        audit(db, "screen_deleted")
        return {"ok": True}

    return api

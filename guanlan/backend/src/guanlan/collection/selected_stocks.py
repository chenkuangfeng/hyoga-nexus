"""显式选股采集。仅冻结名单内的个股接口，不修改自选或扩大计划的授权。"""

from datetime import datetime
from typing import Literal

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..market.windows import ZONE, cutoff
from ..service import audit
from ..stock_tracking import STOCK
from .catalog import DERIVED, OWNER, available_markets, is_market_wide


class StockBatch(BaseModel, extra="forbid"):
    """用户当前选择，后端按实际自选关系或龙虎榜记录复核。"""

    origin: Literal["watch", "dragon"]
    symbols: list[str] = Field(min_length=1, max_length=500)
    dataset: str | None = None
    years: int = Field(default=1, ge=1, le=10)


def members(db, origin, symbols):
    """获取允许采集的代码及成员版本。自选移除再加入后旧授权失效。"""
    if origin == "watch":
        rows = db.execute(
            "SELECT symbol,added_at FROM watchlist_item WHERE symbol=ANY(%s) ORDER BY symbol FOR SHARE",
            (symbols,),
        )
        return {r["symbol"]: r["added_at"].isoformat() for r in rows}
    rows = db.execute(
        "SELECT DISTINCT security_id FROM lhb_event WHERE security_id=ANY(%s)",
        (symbols,),
    )
    return {r["security_id"]: True for r in rows}


def enqueue(db, data: StockBatch, key: str):
    """按数据集建独立任务，去重相同请求，拒绝不在当前列表的股票。"""
    from .plans import category

    symbols = sorted(set(data.symbols))
    if not all(STOCK.fullmatch(s) for s in symbols):
        raise HTTPException(422, "invalid_input")
    db.execute("SELECT pg_advisory_xact_lock(7019, 'job'::regclass::int)")
    batch = f"selected:{data.origin}:{key}"
    previous = list(
        db.execute(
            "SELECT id FROM job WHERE payload->>'selected_batch'=%s ORDER BY id",
            (batch,),
        )
    )
    if previous:
        return [r["id"] for r in previous]
    allowed = members(db, data.origin, symbols)
    if set(allowed) != set(symbols):
        raise HTTPException(409, "scope_changed")
    now = datetime.now(ZONE)
    ids = []
    ordered = sorted(
        OWNER, key=lambda ds: -1 if ds == "交易状态" else int(ds in DERIVED)
    )
    for ds in ordered:
        if (data.dataset and ds != data.dataset) or is_market_wide("auto", ds):
            continue
        markets = sorted(available_markets("auto", ds))
        group = [s for s in symbols if s[:2] in markets]
        if not group:
            continue
        if db.execute(
            """SELECT 1 FROM job WHERE state IN ('queued','running') AND payload->>'unit_dataset'=%s
            AND payload->'selected_members' ?| %s""",
            (ds, group),
        ).fetchone():
            raise HTTPException(409, "stock_sync_conflict")
        plan = category(OWNER[ds], ds)
        payload = {
            "selected_batch": batch,
            "selected_origin": data.origin,
            "selected_members": {s: allowed[s] for s in group},
            "unit_dataset": ds,
            "stock_plans": [plan],
            "operation": "history",
            "daily_end": str(cutoff(now)),
            "end": str(now.date()),
            "rate": 60,
            "selection": {
                "source": "auto",
                "rules": {},
                "datasets": [ds],
                "symbols": group,
                "years": data.years,
                "retries": 1,
                "retry_delay": 2,
            },
            "resolved": [
                (ds, m, [s for s in group if s[:2] == m])
                for m in sorted({s[:2] for s in group})
            ],
        }
        ids.append(
            db.execute(
                """INSERT INTO job(kind,request_key,payload,trigger_type)
            VALUES ('collection',%s,%s,'manual') RETURNING id""",
                (batch + ":" + ds, Jsonb(payload)),
            ).fetchone()["id"]
        )
    if not ids:
        raise HTTPException(422, "unsupported_source")
    audit(db, "selected_stocks_submitted")
    return ids


def restart(db, job_id: int, key: str):
    """复用原选股任务的指标、名单和年限，按当前权限与最新截止日重新查缺。"""
    row = db.execute(
        """SELECT payload FROM job WHERE id=%s AND kind='collection'
        AND payload ? 'selected_members' AND state NOT IN ('queued','running')""",
        (job_id,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "scope_changed")
    payload = row["payload"]
    return enqueue(
        db,
        StockBatch(
            origin=payload["selected_origin"],
            symbols=list(payload["selected_members"]),
            years=payload["selection"]["years"],
            dataset=payload["unit_dataset"],
        ),
        key,
    )

"""个人估值工具。全部金额为交易币种元，股数为股，增长率及权重为小数。"""

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..market.windows import ZONE
from ..service import audit
from ..watchlist import SymbolStr, _latest_dataset_rows, _lock_symbol
from . import financial_health as fh
from . import fundamentals

Rate = Annotated[float, Field(ge=-0.5, le=1, allow_inf_nan=False)]
Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Positive = Annotated[float, Field(gt=0, le=1e20, allow_inf_nan=False)]
Amount = Annotated[float, Field(ge=-1e20, le=1e20, allow_inf_nan=False)]


class Capital(BaseModel, extra="forbid"):
    """按市值权重计算资本成本，beta 由使用者指定。"""

    risk_free: Unit
    premium: Unit
    beta: float = Field(ge=-5, le=5)
    debt_cost: Unit
    debt_weight: Unit
    tax: Unit


class Scenario(BaseModel, extra="forbid"):
    """FCFF 由用户确认，禁止把经营净现金流直接视作企业自由现金流。"""

    fcff: Positive
    net_debt: Amount
    minority: Annotated[float, Field(ge=0, le=1e20)]
    shares: Positive
    growth: Rate
    terminal: Rate
    wacc: Unit | None = None
    capital: Capital | None = None


class Request(BaseModel, extra="forbid"):
    """不传 scenario 只预览体检与可比倍数。"""

    as_of: date
    manufacturing: bool = False
    peers: list[SymbolStr] = Field(default_factory=list, max_length=10)
    scenario: Scenario | None = None


def _money(x: Decimal) -> str:
    return format(x, ".6f")


def dcf(scenario: Scenario, market_cap: float | None) -> dict:
    """五年线性收敛、年末折现和 Gordon 终值。敏感性格点独立校验。"""
    if (scenario.wacc is None) == (scenario.capital is None):
        raise HTTPException(422, "discount_method")
    d = {
        k: Decimal(str(v))
        for k, v in scenario.model_dump(exclude_none=True, exclude={"capital"}).items()
    }
    equity_cost = None
    if scenario.capital:
        cap = {k: Decimal(str(v)) for k, v in scenario.capital.model_dump().items()}
        equity_cost = cap["risk_free"] + cap["beta"] * cap["premium"]
        wacc = (1 - cap["debt_weight"]) * equity_cost + cap["debt_weight"] * cap[
            "debt_cost"
        ] * (1 - cap["tax"])
    else:
        wacc = d["wacc"]
    terminal = d["terminal"]
    if not 0 < wacc <= 1:
        raise HTTPException(422, "discount_method")
    if terminal >= wacc:
        raise HTTPException(422, "terminal_growth")
    adjustments = d["net_debt"] + d["minority"]

    def project(rate, g):
        cash = d["fcff"]
        rows = []
        total = Decimal(0)
        for year in range(1, 6):
            growth = d["growth"] + (g - d["growth"]) * (year - 1) / 4
            cash *= 1 + growth
            factor = 1 / (1 + rate) ** year
            total += cash * factor
            rows.append(
                {
                    "year": year,
                    "growth": float(growth),
                    "cash": _money(cash),
                    "factor": _money(factor),
                    "pv": _money(cash * factor),
                }
            )
        tv = cash * (1 + g) / (rate - g)
        return rows, total, tv, tv * factor

    rows, pv, tv, pv_terminal = project(wacc, terminal)
    ev = pv + pv_terminal
    equity = ev - adjustments
    reference = (
        Decimal(str(market_cap)) + adjustments
        if market_cap and market_cap > 0
        else None
    )
    deviation = ev / reference - 1 if reference is not None and reference > 0 else None
    notes = []
    if pv_terminal / ev > Decimal(".75"):
        notes.append("终值现值超过企业价值的 75%，请复核长期假设")
    if deviation is None:
        notes.append("缺少正的同口径参考企业价值，未计算偏离率")
    elif abs(deviation) > Decimal(".30"):
        notes.append("相对参考企业价值的偏离超过 30%，请复核输入")
    if equity <= 0:
        notes.append("模型股权价值非正，每股估算不具备价格参考意义")
    grid = []
    for i in (-1, 0, 1):
        rate = wacc + Decimal(".01") * i
        cells = []
        for j in (-1, 0, 1):
            g = terminal + Decimal(".01") * j
            value = None
            if rate > 0 and rate > g:
                _, explicit, _, tail = project(rate, g)
                value = _money((explicit + tail - adjustments) / d["shares"])
            cells.append({"terminal": float(g), "per_share": value})
        grid.append({"wacc": float(rate), "cells": cells})
    return {
        "model": "fcff-fade-5-v1",
        "wacc": float(wacc),
        "equity_cost": float(equity_cost) if equity_cost is not None else None,
        "rows": rows,
        "pv": _money(pv),
        "terminal_value": _money(tv),
        "pv_terminal": _money(pv_terminal),
        "terminal_weight": float(pv_terminal / ev),
        "enterprise": _money(ev),
        "equity": _money(equity),
        "per_share": _money(equity / d["shares"]),
        "reference_ev": _money(reference) if deviation is not None else None,
        "deviation": float(deviation) if deviation is not None else None,
        "grid": grid,
        "notes": notes,
    }


def _base(db, symbol: str, as_of: date) -> tuple[dict, dict | None]:
    data = fundamentals.snapshot(db, symbol, as_of)
    years = fh.annuals(data["reports"], symbol.startswith("HK."))
    latest = next(iter(data["history"]), None)
    market_cap = None
    if latest and latest["body"].get("currency", data["currency"]) == data["currency"]:
        market_cap = fh.number(latest["body"].get("market_cap"))
    shares = next(
        (
            r
            for r in _latest_dataset_rows(db, symbol, "股本", 24, as_of=as_of)
            if fundamentals._visible(r["body"], as_of)
            and (fh.number(r["body"].get("total_shares")) or 0) > 0
        ),
        None,
    )
    pledges = data["events"]["股份质押"]
    return {
        "annuals": years,
        "currency": data["currency"],
        "market_cap": market_cap,
        "market_day": latest["business_date"] if latest else None,
        "market_provider": latest["provider"] if latest else None,
        "shares": fh.number(shares["body"]["total_shares"]) if shares else None,
        "shares_day": shares["business_date"] if shares else None,
        "pledges": [
            {
                "day": p["business_date"],
                "holder": p["body"].get("holder"),
                "shares": p["body"].get("shares"),
                "provider": p["provider"],
            }
            for p in pledges[:5]
        ],
        "missing_filing_dates": data["missing_filing_dates"],
    }, latest


def evaluate(db, symbol: str, request: Request) -> dict:
    """锁定归档清理边界，显式折现请求保存快照，纯体检只读。"""
    if request.as_of > datetime.now(ZONE).date():
        raise HTTPException(422, "invalid_input")
    if request.scenario:
        _lock_symbol(db, symbol)
    base, latest = _base(db, symbol, request.as_of)
    years = base["annuals"]
    cap = base["market_cap"]
    if not years or years[0]["currency"] != base["currency"]:
        cap = None
    result = {
        "symbol": symbol,
        "inputs": request.model_dump(mode="json"),
        **base,
        "health": fh.health(years, cap, request.manufacturing),
        "comparison": fh.compare(db, symbol, request.peers, request.as_of, latest),
    }
    if not request.scenario:
        return result
    result["dcf"] = dcf(request.scenario, base["market_cap"])
    raw = json.dumps(
        result, default=lambda v: v.isoformat(), sort_keys=True, allow_nan=False
    )
    digest = hashlib.sha256(raw.encode()).hexdigest()
    row = db.execute(
        """INSERT INTO valuation_snapshot(symbol,digest,payload)
        VALUES(%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
        (symbol, digest, Jsonb(json.loads(raw))),
    ).fetchone()
    if row:
        audit(db, "valuation_saved")
    else:
        row = db.execute(
            "SELECT id FROM valuation_snapshot WHERE symbol=%s AND digest=%s",
            (symbol, digest),
        ).fetchone()
    return {**result, "id": row["id"]}


def history(db, symbol: str) -> list[dict]:
    """展示最近 30 个估值情景，按保存时间倒序。"""
    return db.execute(
        """SELECT id,created_at,payload#>>'{inputs,as_of}' AS as_of,
        payload#>>'{dcf,per_share}' AS per_share FROM valuation_snapshot
        WHERE symbol=%s ORDER BY id DESC LIMIT 30""",
        (symbol,),
    ).fetchall()


def replay(db, symbol: str, version: int) -> dict:
    """只读取指定标的的已存结果，不使用最新财报重算。"""
    row = db.execute(
        "SELECT payload FROM valuation_snapshot WHERE symbol=%s AND id=%s",
        (symbol, version),
    ).fetchone()
    if not row:
        raise HTTPException(404, "valuation_missing")
    return {**row["payload"], "id": version}

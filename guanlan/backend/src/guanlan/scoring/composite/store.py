"""固定交易所样本池，按评分日读取本地已披露指标。"""

import hashlib
import itertools
import json
from collections import defaultdict
from math import isfinite
from statistics import pstdev

from psycopg.types.json import Jsonb

from ...quant.basket import values
from ...research.fundamentals import _day
from ...selection.engine import adjusted
from ...selection.store import Gap, bars
from .engine import combine, percentiles


def raw_inputs(db, market, end):
    """日线断档不跨越，风险用可比收盘，估值只接受正值。"""
    days = [
        r["business_date"]
        for r in db.execute(
            """SELECT business_date FROM trade_calendar
        WHERE market=%s AND business_date<=%s AND is_open ORDER BY business_date DESC LIMIT 21""",
            (market, end),
        )
    ][::-1]
    data = defaultdict(dict)
    for r in db.facts(
        "valuation_daily",
        "SELECT symbol, pe,pb FROM valuation_daily WHERE business_date=? AND symbol LIKE ?",
        [end, market + ".%"],
        lo=end,
        hi=end,
    ):
        for key in ("pe", "pb"):
            if (r[key] or 0) > 0:
                data[r["symbol"]][key] = float(r[key])
    for r in db.execute(
        """SELECT symbol,roe,revenue_yoy,extra FROM financial_indicator
        WHERE market=%s AND business_date<=%s ORDER BY business_date,id""",
        (market, end),
    ):
        extra = r["extra"] or {}
        dates = [
            _day(extra[k])
            for k in (
                "filing_date",
                "published_at",
                "notice_date",
                "publish_date",
                "announcement_date",
                "disclosure_date",
                "announce_date",
            )
            if extra.get(k)
        ]
        if not dates:
            continue
        if extra.get("source_updated_at"):
            dates.append(_day(extra["source_updated_at"]))
        if all(dates) and max(dates) < end:
            data[r["symbol"]].update(
                roe=float(r["roe"]) if r["roe"] is not None else None,
                growth=float(r["revenue_yoy"])
                if r["revenue_yoy"] is not None
                else None,
            )
    if not days or days[-1] != end:
        return data
    flows = defaultdict(dict)
    for r in db.execute(
        """SELECT symbol,business_date,net FROM capital_flow WHERE market=%s
        AND bucket='主力' AND business_date=ANY(%s) AND net IS NOT NULL""",
        (market, days[-5:]),
    ):
        flows[r["symbol"]][r["business_date"]] = float(r["net"])
    symbols = [
        r["symbol"]
        for r in db.facts(
            "daily_bar",
            "SELECT DISTINCT symbol FROM daily_bar WHERE day=? AND symbol LIKE ? AND adjust='none'",
            [end, market + ".%"],
            lo=end,
            hi=end,
        )
    ]
    for s, series in bars(db, symbols, days).items():
        recent = [series.get(d, {}).get("amount") for d in days[-5:]]
        if len(flows[s]) == 5 and all(a and a > 0 for a in recent):
            data[s]["flow"] = sum(flows[s].values()) / sum(recent)
        if len(series) != 21 or not all(
            (r["volume"] or 0) > 0 for r in series.values()
        ):
            continue
        prices = adjusted([series[d] for d in days])
        if prices:
            close = [p[0] for p in prices]
            data[s].update(
                volatility=pstdev(b / a - 1 for a, b in itertools.pairwise(close)),
                drawdown=max(1 - x / max(close[: i + 1]) for i, x in enumerate(close)),
            )
    return data


def calculate(db, day, spec):
    """排名不随勾选范围改变。可选量化分缺失时其余分项仍可查看。"""
    symbols = spec["symbols"]
    technical = {
        r["symbol"]: float(r["total"])
        for r in db.facts(
            "technical_score",
            "SELECT symbol,total FROM technical_score WHERE day=? AND version=? AND total IS NOT NULL",
            [day, spec["technical"]],
            lo=day,
            hi=day,
        )
    }
    warning = None
    try:
        quant = values(db, day, spec["bj"], spec["factors"])
    except Gap as exc:
        warning = str(exc)
        quant = {}
    results = []
    for market in sorted({s[:2] for s in symbols}):
        inputs = raw_inputs(db, market, day)
        ranks = percentiles(inputs)
        for s in symbols:
            if not s.startswith(market + "."):
                continue
            raw = {
                k: v if v is not None and isfinite(v) else None
                for k, v in inputs.get(s, {}).items()
            }
            try:
                detail = combine(raw, ranks[s], technical.get(s), quant.get(s, {}))
            except (ArithmeticError, ValueError):
                results.append(
                    {
                        "symbol": s,
                        "error": "分项数值无效",
                        "total": None,
                        "coverage": 0,
                        "scores": {},
                        "contributions": {},
                        "parts": {},
                        "technical": spec["technical"],
                    }
                )
                continue
            detail["missing"] = [
                key for key, value in detail["scores"].items() if value is None
            ]
            detail.update(
                symbol=s, technical=spec["technical"], factors=spec["factors"]
            )
            digest = hashlib.sha256(
                json.dumps(detail, sort_keys=True).encode()
            ).hexdigest()
            db.execute(
                """INSERT INTO composite_score VALUES(%s,%s,'v1',%s,%s)
                ON CONFLICT(symbol,day,version,digest) DO UPDATE SET created_at=clock_timestamp()""",
                (s, day, digest, Jsonb(detail)),
            )
            results.append(detail)
    return {"items": results, "warning": warning}

"""评分只读视图。同日、同版本、当前自选池先排名再筛选。"""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from ..watchlist import SymbolStr
from .config import Rules
from .engine import empty
from .model import statistics

FIELDS = {
    "totalScore",
    "baseScore",
    "riskScore",
    "maScore",
    "macdScore",
    "volScore",
    "rsiScore",
    "kdjScore",
    "bollScore",
    "scoreChange1d",
    "scoreChange3d",
    "scoreChange5d",
    "scoreChange10d",
    "scoreAvg5d",
    "scoreAvg10d",
    "scoreMax20d",
    "scoreMin20d",
    "rank",
    "percentile",
}


class Selection(BaseModel, extra="forbid"):
    """省略股票则为全部自选，省略版本则为当前版本。"""

    symbols: list[SymbolStr] | None = Field(None, min_length=1, max_length=10000)
    tradeDate: date | None = None
    ruleVersion: str | None = Field(None, max_length=64)


class Run(Selection):
    rebuild: bool = False
    details: bool = True


class Search(Selection):
    sortBy: str = "totalScore"
    direction: Literal["asc", "desc"] = "desc"
    minimum: dict[str, float] = Field(default_factory=dict)
    maximum: dict[str, float] = Field(default_factory=dict)
    grades: list[Literal["S", "A", "B", "C", "D", "E", "F"]] | None = None
    offset: int = Field(0, ge=0)
    limit: int = Field(200, ge=1, le=10000)
    details: bool = True

    @model_validator(mode="after")
    def fields_known(self):
        if not {self.sortBy, *self.minimum, *self.maximum} <= FIELDS:
            raise ValueError("不支持的评分字段")
        return self


def ranked(db, version, first, end, symbols=None, details=True):
    """同分同名次；百分位为不高于本股的有效股票占比，最高为 100。"""
    projection = "s.result" if details else "s.result - 'scoreDetails' - 'riskDetails'"
    return db.execute(
        f"""
        WITH pool AS (
          SELECT t.symbol,t.day,t.total,coalesce(nullif(w.alias,''),m.name,'') AS name,
            rank() OVER (PARTITION BY t.day ORDER BY t.total DESC NULLS LAST) AS place,
            count(t.total) OVER (PARTITION BY t.day) AS n
          FROM technical_score t JOIN watchlist_item w USING(symbol)
          LEFT JOIN security_directory m USING(symbol)
          WHERE t.version=%s AND t.day BETWEEN %s AND %s)
        SELECT p.symbol,p.name,p.day,{projection} AS result,
          CASE WHEN p.total IS NOT NULL THEN place END AS rank,
          CASE WHEN p.total IS NOT NULL THEN 100.0*(n-place+1)::float8/nullif(n,0) END AS percentile
        FROM pool p JOIN technical_score s ON p.symbol=s.symbol AND p.day=s.day AND s.version=%s
        WHERE (%s::text[] IS NULL OR p.symbol=ANY(%s)) ORDER BY p.day DESC,p.symbol
    """,
        (version, first, end, version, symbols, symbols),
    ).fetchall()


def unpack(row, version):
    return row["result"] | {
        "stockCode": row["symbol"],
        "stockName": row["name"],
        "tradeDate": row["day"],
        "ruleVersion": version,
        "rank": row["rank"],
        "percentile": row["percentile"],
    }


def search(db, version, rules: Rules, q: Search, end: date):
    """按日批量返回，未入库项保留状态与空分值，支持多字段组合范围。"""
    day = (
        q.tradeDate
        or db.execute(
            """SELECT max(day) AS day FROM technical_score JOIN watchlist_item USING(symbol)
         WHERE version=%s AND day<=%s AND (%s::text[] IS NULL OR symbol=ANY(%s))""",
            (version, end, q.symbols, q.symbols),
        ).fetchone()["day"]
    )
    items = {}
    if day:
        items = {
            r["symbol"]: unpack(r, version)
            for r in ranked(db, version, day, day, q.symbols, q.details)
        }
    members = db.execute(
        """SELECT w.symbol,coalesce(nullif(w.alias,''),m.name,'') AS name,s.suspended FROM watchlist_item w
        LEFT JOIN security_directory m ON m.symbol=w.symbol
        LEFT JOIN security_status s ON s.symbol=w.symbol AND s.business_date=%s
        WHERE (%s::text[] IS NULL OR w.symbol=ANY(%s)) ORDER BY w.symbol""",
        (day, q.symbols, q.symbols),
    ).fetchall()
    symbols = [r["symbol"] for r in members]
    present = (
        {
            r["symbol"]
            for r in db.facts(
                "daily_bar",
                "SELECT symbol FROM daily_bar WHERE day=? AND symbol=ANY(?)",
                (day, symbols),
                symbols=symbols,
                lo=day,
                hi=day,
            )
        }
        if day
        else set()
    )
    for row in members:
        if row["symbol"] not in items:
            status = (
                "suspended"
                if row["suspended"]
                else "missing"
                if day and row["symbol"] not in present
                else "pending"
            )
            items[row["symbol"]] = (
                empty(status)
                | statistics([], rules)
                | {
                    "stockCode": row["symbol"],
                    "stockName": row["name"],
                    "tradeDate": day,
                    "rank": None,
                    "percentile": None,
                    "ruleVersion": version,
                }
            )
    filtered = [
        r
        for r in items.values()
        if (not q.grades or r["grade"] in q.grades)
        and all(r[k] is not None and r[k] >= v for k, v in q.minimum.items())
        and all(r[k] is not None and r[k] <= v for k, v in q.maximum.items())
    ]
    sign = 1 if q.direction == "asc" else -1
    filtered.sort(
        key=lambda r: (r[q.sortBy] is None, sign * (r[q.sortBy] or 0), r["stockCode"])
    )
    return {
        "tradeDate": day,
        "ruleVersion": version,
        "total": len(filtered),
        "items": filtered[q.offset : q.offset + q.limit],
    }

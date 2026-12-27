"""仅负责标准日线的版本存储和清单摘要，不依赖供应商。"""

from datetime import date

from psycopg import Connection

from ..service import daily_symbols
from .contracts import Page


def save(
    db: Connection, job_id: int, symbol: str, start: date | None, page: Page
) -> int:
    """腾讯与批量采集共用 DuckDB 日线字段组更新规则。"""
    count = db.merge(
        "daily_bar",
        [
            {
                **row,
                "symbol": symbol,
                "fetched_at": page.fetched_at,
                "provider": page.provider,
                "currency": page.currency,
                "adjust": "none",
                "job_id": job_id,
            }
            for row in page.rows
        ],
    )
    # 定点补采只写事实，不声明此前整段历史已请求。
    if start is None:
        return count
    db.execute(
        """INSERT INTO daily_source VALUES (%s,%s,%s,%s) ON CONFLICT(symbol) DO UPDATE
      SET name=excluded.name,checked_at=excluded.checked_at,
      requested_from=least(daily_source.requested_from,excluded.requested_from)""",
        (symbol, page.name, page.fetched_at, start),
    )
    return count


def summary(db: Connection) -> list[dict]:
    """返回日线范围内的证券及最近实收记录，未同步也保留行。"""
    symbols = daily_symbols(db)
    sources = db.execute(
        """SELECT a.symbol,s.name,s.checked_at FROM unnest(%s::text[]) a(symbol)
                            LEFT JOIN daily_source s USING(symbol) ORDER BY a.symbol""",
        (symbols,),
    )
    bars = latest(db, symbols)
    return [
        {
            **r,
            **{
                k: bars[r["symbol"]][k]
                for k in (
                    "day",
                    "closing",
                    "currency",
                    "provider",
                    "adjust",
                    "first_day",
                    "bars",
                )
            },
        }
        for r in sources
    ]


def latest(db, symbols):
    """每只授权证券的最新及前一交易日概览，无行情时仍返回空字段。"""
    if not symbols:
        return {}
    rows = db.facts(
        "daily_bar",
        """WITH recent AS (
       SELECT *,min(day) OVER (PARTITION BY symbol) AS first_day,
         count(*) OVER (PARTITION BY symbol) AS bars,
         lag(closing) OVER (PARTITION BY symbol ORDER BY day) AS prev_close
       FROM daily_bar WHERE symbol=ANY(?)
       QUALIFY row_number() OVER (PARTITION BY symbol ORDER BY day DESC)=1)
       SELECT a.symbol,r.* EXCLUDE(symbol,bars),coalesce(r.bars,0) AS bars
       FROM unnest(?::VARCHAR[]) a(symbol) LEFT JOIN recent r USING(symbol)""",
        (symbols, symbols),
        symbols=symbols,
    )
    return {r["symbol"]: r for r in rows}

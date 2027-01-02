"""仅负责标准日线的版本存储和清单摘要，不依赖供应商。"""

from datetime import date

from psycopg import Connection

from ..service import daily_symbols
from .contracts import Page


def record_request(db: Connection, symbol: str, start: date, checked_at=None) -> None:
    """更新日线请求起点，不推断整个请求区间已覆盖或改写其他来源的增量范围。"""
    db.execute(
        """INSERT INTO collection_cursor(dataset,market,symbol,requested_from,last_synced_at)
           VALUES ('日线',%s,%s,%s,coalesce(%s,clock_timestamp()))
           ON CONFLICT(dataset,market,symbol) DO UPDATE SET
             requested_from=least(collection_cursor.requested_from,excluded.requested_from),
             last_synced_at=greatest(collection_cursor.last_synced_at,excluded.last_synced_at)""",
        (symbol.split(".")[0], symbol, start, checked_at),
    )


def save(
    db: Connection, job_id: int, symbol: str, start: date | None, page: Page
) -> int:
    """腾讯与批量采集共用 DuckDB 日线字段组更新规则。"""
    from ..collection.receipts import record

    record(
        db,
        job_id,
        "日线",
        symbol.split(".")[0],
        page.provider,
        [
            {
                "s": symbol,
                "d": r["day"],
                "b": {
                    **r,
                    "security_id": symbol,
                    "trade_date": r["day"],
                    "open": r["opening"],
                    "close": r["closing"],
                    "adjust": "none",
                },
            }
            for r in page.rows
        ],
    )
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
        track=start is not None,
    )
    # 定点补采只写事实，不声明此前整段历史已请求。
    if start is None:
        return count
    record_request(db, symbol, start, page.fetched_at)
    return count


def summary(db: Connection) -> list[dict]:
    """返回日线范围内的证券及最近实收记录，未同步也保留行。"""
    symbols = daily_symbols(db)
    sources = db.execute(
        """SELECT a.symbol,m.name,c.last_synced_at AS checked_at
           FROM unnest(%s::text[]) a(symbol)
           LEFT JOIN security_directory m USING(symbol)
           LEFT JOIN collection_cursor c ON c.dataset='日线' AND c.symbol=a.symbol
             AND c.market=split_part(a.symbol,'.',1) ORDER BY a.symbol""",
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

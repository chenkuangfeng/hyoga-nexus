"""仅负责标准日线的版本存储和清单摘要，不依赖供应商。"""

from datetime import date

from psycopg import Connection
from psycopg.types.json import Jsonb

from ..service import daily_symbols
from .contracts import Page


def save(db: Connection, job_id: int, symbol: str, start: date, page: Page) -> int:
    """页内只追加变更行；调用者在本事务持有有效任务与清单锁。"""
    count = db.execute(
        """
    INSERT INTO daily_bar(
      symbol,day,fetched_at,provider,currency,adjust,
      opening,high,low,closing,
      previous_close,raw_volume,volume_unit,volume,amount,turnover,change,change_pct,amplitude,
      job_id
    )
    SELECT %s,r.day,%s,%s,%s,'none',
           r.opening,r.high,r.low,r.closing,
           r.previous_close,r.raw_volume,r.volume_unit,r.volume,r.amount,r.turnover,r.change,r.change_pct,r.amplitude,
           %s
    FROM jsonb_to_recordset(%s) AS r(
      day date,opening numeric,closing numeric,high numeric,low numeric,
      previous_close numeric,raw_volume numeric,volume_unit text,volume numeric,
      amount numeric,turnover numeric,change numeric,change_pct numeric,amplitude numeric
    )
    LEFT JOIN LATERAL (SELECT * FROM daily_bar WHERE symbol=%s AND day=r.day ORDER BY fetched_at DESC LIMIT 1) old ON true
    WHERE (
      old.opening,old.high,old.low,old.closing,
      old.raw_volume,old.volume,old.amount,old.turnover
    ) IS DISTINCT FROM (
      r.opening,r.high,r.low,r.closing,
      r.raw_volume,r.volume,r.amount,r.turnover
    )
    """,
        (
            symbol,
            page.fetched_at,
            page.provider,
            page.currency,
            job_id,
            Jsonb(page.rows),
            symbol,
        ),
    ).rowcount
    db.execute(
        """INSERT INTO daily_source VALUES (%s,%s,%s,%s) ON CONFLICT(symbol) DO UPDATE
      SET name=excluded.name,checked_at=excluded.checked_at,
      requested_from=least(daily_source.requested_from,excluded.requested_from)""",
        (symbol, page.name, page.fetched_at, start),
    )
    return count


def summary(db: Connection) -> list[dict]:
    """返回日线范围内的证券及最近实收记录，未同步也保留行。"""
    return db.execute(
        """
      WITH active AS (SELECT unnest(%s::text[]) AS symbol)
      SELECT a.symbol,s.name,s.checked_at,b.day,b.closing,b.currency,b.provider,b.adjust,
             stats.first_day,stats.bars
      FROM active a LEFT JOIN daily_source s USING(symbol)
      LEFT JOIN LATERAL (SELECT * FROM daily_bar WHERE symbol=a.symbol ORDER BY day DESC,fetched_at DESC LIMIT 1) b ON true
      LEFT JOIN LATERAL (SELECT min(day) first_day,count(DISTINCT day) bars FROM daily_bar WHERE symbol=a.symbol) stats ON true
      ORDER BY a.symbol""",
        (daily_symbols(db),),
    ).fetchall()

"""仅负责标准日线的版本存储和清单摘要，不依赖供应商。"""

from datetime import date

from psycopg import Connection
from psycopg.types.json import Jsonb

from ..service import daily_symbols
from .contracts import Page

# 两个入口共用。只要收到数值就替换整组，不能把旧单位或旧分母附在新数值上。
DAILY_CONFLICT = """
    ON CONFLICT (symbol, day) DO UPDATE SET
      fetched_at = EXCLUDED.fetched_at,
      provider = EXCLUDED.provider,
      currency = EXCLUDED.currency,
      adjust = EXCLUDED.adjust,
      opening = EXCLUDED.opening,
      high = EXCLUDED.high,
      low = EXCLUDED.low,
      closing = EXCLUDED.closing,
      previous_close = COALESCE(EXCLUDED.previous_close, daily_bar.previous_close),
      reference_price = COALESCE(EXCLUDED.reference_price, daily_bar.reference_price),
      raw_volume = CASE WHEN EXCLUDED.raw_volume IS NOT NULL OR EXCLUDED.volume IS NOT NULL
                       THEN EXCLUDED.raw_volume ELSE daily_bar.raw_volume END,
      volume_unit = CASE WHEN EXCLUDED.raw_volume IS NOT NULL OR EXCLUDED.volume IS NOT NULL
                       THEN EXCLUDED.volume_unit ELSE daily_bar.volume_unit END,
      volume = CASE WHEN EXCLUDED.raw_volume IS NOT NULL OR EXCLUDED.volume IS NOT NULL
                       THEN EXCLUDED.volume ELSE daily_bar.volume END,
      amount = COALESCE(EXCLUDED.amount, daily_bar.amount),
      turnover = COALESCE(EXCLUDED.turnover, daily_bar.turnover),
      turnover_basis = CASE WHEN EXCLUDED.turnover IS NOT NULL
                       THEN EXCLUDED.turnover_basis ELSE daily_bar.turnover_basis END,
      change = COALESCE(EXCLUDED.change, daily_bar.change),
      change_pct = COALESCE(EXCLUDED.change_pct, daily_bar.change_pct),
      amplitude = COALESCE(EXCLUDED.amplitude, daily_bar.amplitude),
      job_id = EXCLUDED.job_id
    WHERE (
      daily_bar.currency,daily_bar.adjust,
      daily_bar.opening,daily_bar.high,daily_bar.low,daily_bar.closing,
      daily_bar.previous_close,daily_bar.reference_price,
      daily_bar.amount,
      daily_bar.change,daily_bar.change_pct,daily_bar.amplitude
    ) IS DISTINCT FROM (
      EXCLUDED.currency,EXCLUDED.adjust,
      EXCLUDED.opening,EXCLUDED.high,EXCLUDED.low,EXCLUDED.closing,
      COALESCE(EXCLUDED.previous_close, daily_bar.previous_close),
      COALESCE(EXCLUDED.reference_price, daily_bar.reference_price),
      COALESCE(EXCLUDED.amount, daily_bar.amount),
      COALESCE(EXCLUDED.change, daily_bar.change),
      COALESCE(EXCLUDED.change_pct, daily_bar.change_pct),
      COALESCE(EXCLUDED.amplitude, daily_bar.amplitude)
    )
    OR (
      (EXCLUDED.raw_volume IS NOT NULL OR EXCLUDED.volume IS NOT NULL)
      AND (daily_bar.raw_volume, daily_bar.volume_unit, daily_bar.volume)
          IS DISTINCT FROM (EXCLUDED.raw_volume, EXCLUDED.volume_unit, EXCLUDED.volume)
    )
    OR (
      EXCLUDED.turnover IS NOT NULL
      AND (daily_bar.turnover, daily_bar.turnover_basis)
          IS DISTINCT FROM (EXCLUDED.turnover, EXCLUDED.turnover_basis)
    )
"""


def save(
    db: Connection, job_id: int, symbol: str, start: date | None, page: Page
) -> int:
    """无版本直接覆盖写入 daily_bar（主键不含 provider），成交量和换手率分别按组更新。"""
    count = db.execute(
        """
    INSERT INTO daily_bar(
      symbol,day,fetched_at,provider,currency,adjust,
      opening,high,low,closing,
      previous_close,reference_price,raw_volume,volume_unit,volume,
      amount,turnover,turnover_basis,change,change_pct,amplitude,
      job_id
    )
    SELECT %s,r.day,%s,%s,%s,'none',
           r.opening,r.high,r.low,r.closing,
           r.previous_close,r.reference_price,r.raw_volume,r.volume_unit,r.volume,
           r.amount,r.turnover,r.turnover_basis,r.change,r.change_pct,r.amplitude,
           %s
    FROM jsonb_to_recordset(%s) AS r(
      day date,opening numeric,closing numeric,high numeric,low numeric,
      previous_close numeric,reference_price numeric,raw_volume numeric,volume_unit text,
      volume numeric,amount numeric,turnover numeric,turnover_basis text,
      change numeric,change_pct numeric,amplitude numeric
    )
    """
        + DAILY_CONFLICT,
        (
            symbol,
            page.fetched_at,
            page.provider,
            page.currency,
            job_id,
            Jsonb(page.rows),
        ), symbols={symbol}, dates={r["day"] for r in page.rows},
    ).rowcount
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

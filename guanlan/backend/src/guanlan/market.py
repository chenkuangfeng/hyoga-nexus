"""腾讯日线适配和增量查询。绝不把实时 qt 快照当作历史价格。"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

import httpx
from psycopg import Connection
from psycopg.types.json import Jsonb

ZONE = ZoneInfo("Asia/Shanghai")
URL = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
DAY = timedelta(days=1)


class SourceError(Exception):
    """错误码可进入任务，不传递原始响应或请求凭据。"""


@dataclass(frozen=True)
class Page:
    name: str
    rows: list[dict]
    fetched_at: datetime


def cutoff(now: datetime) -> date:
    """保守截到本地 18 时，未引入交易日历前只认实际源记录。"""
    local = now.astimezone(ZONE)
    return local.date() if local.hour >= 18 else local.date() - DAY


def start_date(end: date, years: int) -> date:
    """按自然年回溯，闰日映射到二月末。"""
    try:
        return end.replace(year=end.year - years)
    except ValueError:
        return end.replace(year=end.year - years, day=28)


def windows(
    start: date, end: date, earliest: date | None, latest: date | None
) -> Iterator[tuple[date, date]]:
    """近期七日重查修订；历史扩档向前补。每片小于源 640 行上限。"""
    intervals = [(start, end)]
    if earliest and latest:
        tail = max(start, latest - 6 * DAY)
        # 长期停更时从旧水位向后追赶，断点重试不会越过尚未下载的中间页。
        while tail <= end:
            right = min(end, tail + 599 * DAY)
            yield tail, right
            tail = right + DAY
        intervals = [(start, earliest - DAY)]
    for lo, hi in intervals:
        while hi >= lo:
            left = max(lo, hi - 599 * DAY)
            yield left, hi
            hi = left - DAY


def fetch(client: httpx.Client, symbol: str, start: date, end: date) -> Page:
    """提取未复权 day，检验市场代码、日期、唯一性及 OHLC 范围。"""
    market, code = symbol.split(".")
    key = market.lower() + code
    try:
        response = client.get(URL, params={"param": f"{key},day,{start},{end},640,"})
        if response.status_code == 429:
            raise SourceError("rate_limited")
        response.raise_for_status()
        obj = response.json()
        if obj["code"] != 0:
            raise SourceError("source_rejected")
        data = obj["data"][key]
        quote = data["qt"][key]
        if quote[2] != code or not isinstance(quote[1], str) or not quote[1]:
            raise SourceError("invalid_symbol")
        # 本批只覆盖人民币 A 股、港币柜台。不按市场前缀强行折算其他币种。
        if quote[75] != "HKD" if market == "HK" else quote[82] != "CNY":
            raise SourceError("unsupported_currency")
        rows = {}
        for row in data["day"]:
            day = date.fromisoformat(row[0])
            if not start <= day <= end:
                continue
            values = [Decimal(str(n)) for n in row[1:5]]
            if not all(x.is_finite() and 0 < x < 10**10 for x in values):
                raise SourceError("invalid_price")
            opening, closing, high, low = values
            if (
                not low <= min(opening, closing) <= max(opening, closing) <= high
                or day in rows
            ):
                raise SourceError("invalid_bar")
            rows[day] = {
                "day": day.isoformat(),
                "opening": str(opening),
                "closing": str(closing),
                "high": str(high),
                "low": str(low),
            }
        if not rows:
            raise SourceError("no_data")
        return Page(quote[1], list(rows.values()), datetime.now(ZONE))
    except httpx.HTTPError as exc:
        raise SourceError("network_error") from exc
    except (InvalidOperation, ValueError, TypeError, IndexError, KeyError) as exc:
        raise SourceError("invalid_response") from exc


def save(db: Connection, job_id: int, symbol: str, start: date, page: Page) -> int:
    """页内只追加变更行；调用者在本事务持有有效任务与清单锁。"""
    count = db.execute(
        """
    INSERT INTO daily_bar(symbol,day,fetched_at,provider,currency,adjust,opening,high,low,closing,job_id)
    SELECT %s,r.day,%s,'tencent',%s,'none',r.opening,r.high,r.low,r.closing,%s
    FROM jsonb_to_recordset(%s) AS r(day date,opening numeric,closing numeric,high numeric,low numeric)
    LEFT JOIN LATERAL (SELECT * FROM daily_bar WHERE symbol=%s AND day=r.day ORDER BY fetched_at DESC LIMIT 1) old ON true
    WHERE (old.opening,old.high,old.low,old.closing) IS DISTINCT FROM (r.opening,r.high,r.low,r.closing)
    """,
        (
            symbol,
            page.fetched_at,
            "HKD" if symbol.startswith("HK.") else "CNY",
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
    """返回仍在清单中的证券及最近实收记录，未同步也保留行。"""
    return db.execute("""
      WITH active AS (SELECT DISTINCT jsonb_array_elements_text(symbols) AS symbol FROM pool)
      SELECT a.symbol,s.name,s.checked_at,b.day,b.closing,b.currency,b.provider,b.adjust,
             stats.first_day,stats.bars
      FROM active a LEFT JOIN daily_source s USING(symbol)
      LEFT JOIN LATERAL (SELECT * FROM daily_bar WHERE symbol=a.symbol ORDER BY day DESC,fetched_at DESC LIMIT 1) b ON true
      LEFT JOIN LATERAL (SELECT min(day) first_day,count(DISTINCT day) bars FROM daily_bar WHERE symbol=a.symbol) stats ON true
      ORDER BY a.symbol""").fetchall()

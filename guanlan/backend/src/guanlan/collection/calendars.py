"""交易所日历适配与实收日期核对。按各交易所当地日期处理，不推测其他市场。"""

from collections.abc import Iterator
from datetime import date, timedelta

from psycopg import Connection

EXCHANGES = {"SH": "XSHG", "HK": "XHKG"}


def windows(db: Connection, market: str, source: str, start: date, end: date):
    """按同源市场确认边界扩展日历，不扫描已采集范围的内部日期。"""
    from . import modes

    row = db.execute(
        """SELECT checked_from,checked_until FROM collection_cursor
        WHERE dataset='日历' AND market=%s AND symbol='' AND provider=%s""", (market,source)
    ).fetchone() or {}
    return modes.windows("history",start,end,row.get("checked_from"),row.get("checked_until"))


def exchange_days(
    call, ds, market: str, symbols, start: date, end: date, cache
) -> Iterator[dict]:
    """从固定版本的本地交易所规则输出闭区间。保留午休、提前收市和上个交易日。"""
    import exchange_calendars as xc

    if ds != "日历" or market not in EXCHANGES or start > end:
        raise ValueError("unsupported_source")
    code = EXCHANGES[market]
    # 首日可能在长假中，预取前月确认上一开市日。库对越界日期抛错，禁止默认为休市。
    try:
        cal = xc.get_calendar(code, start=start - timedelta(days=31), end=end)
    except ValueError as exc:
        raise ValueError("calendar_out_of_range") from exc
    schedule = cal.schedule
    earlier = schedule.index[schedule.index.date < start]
    previous = earlier[-1].date() if len(earlier) else None
    early = set(cal.early_closes.date)
    by_date = {
        stamp.date(): row for stamp, row in schedule.iterrows() if stamp.date() >= start
    }
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        session = by_date.get(day)
        intervals = []
        if session is not None:
            times = [ts.tz_convert(cal.tz).strftime("%H:%M") for ts in session.dropna()]
            if len(times) not in (2, 4):
                raise ValueError("incomplete")
            intervals = [times[i : i + 2] for i in range(0, len(times), 2)]
        yield {
            "exchange": market,
            "calendar_date": day.isoformat(),
            "timezone": str(cal.tz),
            "is_open": session is not None,
            "half_day": day in early,
            "sessions": intervals,
            "prev_trade_date": previous.isoformat() if previous else None,
            "calendar_code": code,
            "calendar_version": xc.__version__,
        }
        if session is not None:
            previous = day

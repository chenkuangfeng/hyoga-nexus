"""不复权日线的请求截止时间和增量区间。"""

from collections.abc import Iterator
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Shanghai")
DAY = timedelta(days=1)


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
    start: date, end: date, earliest: date | None, latest: date | None, *, revision=0
) -> Iterator[tuple[date, date]]:
    """按配置回看修订，历史扩档只补首段。每片小于源 640 行上限。"""
    intervals = [(start, end)]
    if earliest and latest:
        tail = max(start, latest + (1 - revision) * DAY)
        # 长期停更时从旧水位向后追赶，断点重试不会越过尚未下载的中间页。
        while tail <= end:
            right = min(end, tail + 599 * DAY)
            yield tail, right
            tail = right + DAY
        intervals = [(start, min(end, earliest - DAY))]
    for lo, hi in intervals:
        while hi >= lo:
            left = max(lo, hi - 599 * DAY)
            yield left, hi
            hi = left - DAY

"""日线公共质量约束，不允许越界日期、重复日期或非有限价格入库。"""

from datetime import date, datetime
from decimal import Decimal

from .contracts import Page, RawDaily, SourceError
from .windows import ZONE


def normalize(
    raw: RawDaily, provider: str, symbol: str, start: date, end: date
) -> Page:
    """整页校验通过才返回。忽略区间外的额外行，防止供应商回填越界数据。"""
    if raw.symbol != symbol or not isinstance(raw.name, str) or not raw.name.strip():
        raise SourceError("invalid_symbol")
    if raw.currency != ("HKD" if symbol.startswith("HK.") else "CNY"):
        raise SourceError("unsupported_currency")
    rows = {}
    for row in raw.rows:
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            raise SourceError("invalid_response")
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
        item = {
            "day": day.isoformat(),
            "opening": str(opening),
            "closing": str(closing),
            "high": str(high),
            "low": str(low),
        }
        if len(row) >= 6 and row[5] not in (None, "", "-", "--"):
            raw_vol = Decimal(str(row[5]))
            if not raw_vol.is_finite() or raw_vol < 0:
                raise SourceError("invalid_bar")
            is_hk = symbol.startswith("HK.")
            item["raw_volume"] = str(raw_vol)
            item["volume_unit"] = "share" if is_hk else "lot_100"
            item["volume"] = str(raw_vol if is_hk else raw_vol * 100)
        rows[day] = item
    if not rows:
        raise SourceError("no_data")
    return Page(
        raw.name,
        [rows[d] for d in sorted(rows)],
        datetime.now(ZONE),
        provider,
        raw.currency,
    )

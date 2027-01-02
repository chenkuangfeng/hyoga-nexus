"""日线交易日、复权、报价币种和原始量口径。"""

import pytest
from guanlan.collection.engine import normalize


def bar(market):
    """保留与交易日不同的观测日，防止按观测日落库。"""
    return {
        "security_id": "HK.00700" if market == "HK" else f"{market}.000001",
        "trade_date": "2025-01-06",
        "as_of": "2025-01-07",
        "adjust": "none",
        "open": "5",
        "high": "7",
        "low": "4",
        "close": "6",
    }


@pytest.mark.parametrize("market", ["SH", "SZ", "BJ", "HK"])
def test_daily_currency_and_day(market):
    currency = "HKD" if market == "HK" else "CNY"
    for extra in ({}, {"currency": currency}):
        assert normalize("日线", market, {**bar(market), **extra})[1] == "2025-01-06"
    with pytest.raises(ValueError, match="identity"):
        normalize(
            "日线",
            market,
            {**bar(market), "currency": "CNY" if market == "HK" else "HKD"},
        )


@pytest.mark.parametrize("adjust", ["qfq", "hfq", "unknown"])
def test_daily_adjust(adjust):
    with pytest.raises(ValueError, match="invalid_bar"):
        normalize("日线", "SH", {**bar("SH"), "adjust": adjust})


@pytest.mark.parametrize("unit,shares", [("share", "1.25"), ("lot_100", "125")])
def test_volume_mapping(unit, shares):
    row = {**bar("SH"), "raw_volume": "1.25", "volume_unit": unit}
    normalize("日线", "SH", row.copy())
    normalize("日线", "SH", {**row, "volume": shares})
    with pytest.raises(ValueError, match="invalid_bar"):
        normalize("日线", "SH", {**row, "volume": "12500"})


def test_daily_history_and_tail_do_not_overlap():
    """新水位不足七天时，尾部回看也不能覆盖独立的历史段。"""
    from datetime import date, timedelta

    from guanlan.collection.tables import incremental_ranges

    first = date(2025, 1, 10)
    day = timedelta(days=1)
    start, end = first - 10 * day, first + 2 * day
    assert incremental_ranges("日线", start, end, first, first) == [
        (start, first - day),
        (first + day, end),
    ]
    assert incremental_ranges("日线", start, first - 3 * day, first, first) == [
        (start, first - 3 * day)
    ]

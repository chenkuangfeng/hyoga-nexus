"""BaoStock 只读查询子进程，使用默认安装的 SDK。"""

import contextlib
import json
import sys
from datetime import date
from decimal import Decimal
from typing import Any


def _calendar(result: Any, market: str, start: str, end: str) -> list[dict[str, str | bool]]:
    """收齐 SDK 各页后校验自然日闭区间，避免缺页仍以首尾日期推进水位。"""
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    days: dict[date, bool] = {}
    while result.error_code == "0" and result.next():
        row = dict(zip(result.fields, result.get_row_data(), strict=True))
        day = date.fromisoformat(row["calendar_date"])
        flag = row["is_trading_day"]
        if day in days or not first <= day <= last or flag not in ("0", "1"):
            raise ValueError("invalid_calendar")
        days[day] = flag == "1"
    if result.error_code != "0":
        raise ValueError("source_rejected")
    if first > last or len(days) != (last - first).days + 1:
        raise ValueError("incomplete_calendar")
    return [
        {"exchange": market, "calendar_date": day.isoformat(), "is_open": days[day]}
        for day in sorted(days)
    ]


def query(bs, ds, market, symbol, start, end):
    """仅使用不复权日线，停牌日不伪造价格。"""
    code = symbol.lower()
    if ds == "日历":
        result = bs.query_trade_dates(start_date=start, end_date=end)
        yield from _calendar(result, market, start, end)
        return
    elif ds == "证券":
        result = bs.query_stock_basic(code=code)
    elif ds == "复权因子":
        factor_dates: set[date] = set()
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        result = bs.query_adjust_factor(code=code, start_date=start, end_date=end)
    else:
        fields = "date,code,open,high,low,close,preclose,volume,amount,turn,tradestatus,isST,peTTM,pbMRQ,psTTM"
        result = bs.query_history_k_data_plus(
            code, fields, start_date=start, end_date=end, frequency="d", adjustflag="3"
        )
    while result.error_code == "0" and result.next():
        r = dict(zip(result.fields, result.get_row_data(), strict=True))
        if code and r["code"] != code:
            raise ValueError("identity")
        if ds == "证券":
            if r["code"].startswith(market.lower() + ".") and r["type"] == "1":
                yield {
                    "security_id": r["code"].upper(),
                    "exchange": market,
                    "code": r["code"][3:],
                    "name": r["code_name"],
                    "valid_from": end,
                    "list_date": r["ipoDate"],
                    "delist_date": r["outDate"],
                    "status": r["status"],
                    "observation_only": True,
                }
        elif ds == "复权因子":
            # 除权事件无需连续，但同日多行会在入库时相互覆盖。
            event = date.fromisoformat(r["dividOperateDate"])
            if not first <= event <= last or event in factor_dates:
                raise ValueError("invalid_factor_date")
            factor_dates.add(event)
            factor = Decimal(r["backAdjustFactor"])
            if not factor.is_finite() or factor <= 0:
                raise ValueError("invalid_factor")
            yield {
                "security_id": symbol,
                "trade_date": event.isoformat(),
                "method": "back",
                "factor": r["backAdjustFactor"],
                "base_date": end,
            }
        elif ds == "交易状态":
            if r["tradestatus"] not in ("0", "1"):
                raise ValueError("invalid_status")
            yield {
                "security_id": symbol,
                "trade_date": r["date"],
                "suspended": r["tradestatus"] == "0",
                "risk_tag": r["isST"],
            }
        elif ds == "估值":
            yield {
                "security_id": symbol,
                "trade_date": r["date"],
                "basis": "TTM/MRQ",
                "pe": r["peTTM"],
                "pb": r["pbMRQ"],
                "ps": r["psTTM"],
            }
        elif r["tradestatus"] == "1":
            yield dict(
                security_id=symbol,
                trade_date=r["date"],
                adjust="none",
                previous_close=r["preclose"],
                turnover=str(float(r["turn"]) / 100) if r["turn"] else None,
                **{
                    k: r[k]
                    for k in ("open", "high", "low", "close", "volume", "amount")
                },
            )
    if result.error_code != "0":
        raise ValueError("source_rejected")


if __name__ == "__main__":
    with contextlib.redirect_stdout(sys.stderr):
        import baostock as bs

        if bs.login().error_code != "0":
            raise RuntimeError("login_failed")
        try:
            try:
                rows = list(query(bs, *json.load(sys.stdin)))
            except ValueError as exc:
                if str(exc) == "identity":
                    raise SystemExit(42) from exc
                raise
        finally:
            bs.logout()
    print(json.dumps(rows))

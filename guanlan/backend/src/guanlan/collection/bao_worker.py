"""BaoStock 只读查询子进程，使用默认安装的 SDK。"""

import contextlib
import json
import re
import sys
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from typing import Any


def _rows(result: Any) -> Iterator[dict[str, str]]:
    """遍历 SDK 游标，区分明确的空尾页和续页无响应。调用方须收齐再提交。"""
    while result.error_code == "0" and result.next():
        yield dict(zip(result.fields, result.get_row_data(), strict=True))
    if result.error_code != "0":
        raise ValueError("source_rejected")
    page = getattr(result, "data", None)
    if page:
        from baostock.common.contants import BAOSTOCK_PER_PAGE_COUNT

        # ResultData.next 仅在等于页容量时请求下一页。续页断线会保留旧页和成功码。
        if len(page) == BAOSTOCK_PER_PAGE_COUNT and result.cur_row_num >= len(page):
            raise ValueError("incomplete")


def _calendar(result: Any, market: str, start: str, end: str) -> list[dict[str, str | bool]]:
    """收齐 SDK 各页后校验自然日闭区间，避免缺页仍以首尾日期推进水位。"""
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    days: dict[date, bool] = {}
    for row in _rows(result):
        day = date.fromisoformat(row["calendar_date"])
        flag = row["is_trading_day"]
        if day in days or not first <= day <= last or flag not in ("0", "1"):
            raise ValueError("invalid_calendar")
        days[day] = flag == "1"
    if first > last or len(days) != (last - first).days + 1:
        raise ValueError("incomplete_calendar")
    return [
        {"exchange": market, "calendar_date": day.isoformat(), "is_open": days[day]}
        for day in sorted(days)
    ]


def _dividends(bs: Any, symbol: str, first: date, last: date) -> Iterator[dict]:
    """按除权年份查询一只股票，保留每股税前金额和方案原文，缺项不补零。"""
    if first.year != last.year or first > last or not symbol.startswith(("SH.", "SZ.")):
        raise ValueError("invalid_period")
    result = bs.query_dividend_data(code=symbol.lower(), year=str(first.year), yearType="operate")
    seen = set()
    for r in _rows(result):
        if r["code"] != symbol.lower():
            raise ValueError("identity")
        day = date.fromisoformat(r["dividOperateDate"])
        if day.year != first.year or day in seen:
            raise ValueError("incomplete")
        seen.add(day)
        if not first <= day <= last:
            continue
        event = {
            "security_id": symbol,
            "event_id": f"{symbol}/dividend/{day}",
            "action_type": "分红送转",
            "stage": "已除权除息",
            "ex_date": str(day),
            "record_date": r.get("dividRegistDate"),
            "pay_date": r.get("dividPayDate"),
            "plan": r.get("dividCashStock"),
            "plan_announcement": r.get("dividPlanAnnounceDate"),
            "stock_market_date": r.get("dividStockMarketDate"),
        }
        for field, source in (
            ("cash_per_share", "dividCashPsBeforeTax"),
            ("bonus_ratio", "dividStocksPs"),
            ("transfer_ratio", "dividReserveToStockPs"),
        ):
            raw = r[source]
            if raw not in (None, "", "-", "--"):
                value = Decimal(raw)
                if not value.is_finite() or value < 0:
                    raise ValueError("invalid_dividend")
                event[field] = str(value)
        yield event


# 固定聚合查询白名单。SDK 在隔离进程内执行，父进程逐次分配请求时隙。
MEMBERS = {
    "SH.000300": ("query_hs300_stocks", 300),
    "SH.000016": ("query_sz50_stocks", 50),
    "SH.000905": ("query_zz500_stocks", 500),
    "industry": ("query_stock_industry", None),
}


def _members(bs: Any, group: str, day: date) -> Iterator[dict]:
    """按请求日生成单日观测，来源更新日不等于真实纳入日。"""
    method, expected = MEMBERS[group]
    result = getattr(bs, method)(date=str(day))
    seen = set()
    emitted = 0
    for r in _rows(result):
        symbol = r["code"].upper()
        if not re.fullmatch(r"(SH|SZ|BJ)\.[0-9]{6}", symbol):
            raise ValueError("identity")
        updated = date.fromisoformat(r["updateDate"])
        if updated > day:
            raise ValueError("incomplete")
        taxonomy = "指数"
        group_id = group
        if group == "industry":
            industry = r["industry"].strip()
            taxonomy = r["industryClassification"].strip()
            if not industry or not taxonomy:
                continue
            group_id = f"{taxonomy}:{industry}"
        key = (symbol, taxonomy)
        if key in seen:
            raise ValueError("incomplete")
        seen.add(key)
        if symbol.startswith("BJ."):
            continue
        emitted += 1
        yield {
            "group_id": f"baostock:{group_id}",
            "security_id": symbol,
            "valid_from": str(day),
            "valid_to": str(day + timedelta(days=1)),
            "observation_only": True,
            "source_updated": str(updated),
            "taxonomy": taxonomy,
            "member_name": r.get("code_name"),
        }
    if not emitted or (expected and len(seen) != expected):
        raise ValueError("incomplete")


def query(bs, ds, market, symbol, start, end):
    """按数据集生成标准记录。子进程完整消费生成器后才向父进程返回结果。"""
    if ds == "全市场交易状态":
        # query_all_stock 含指数和非目标证券，主进程再核对冻结范围。
        if start != end or symbol:
            raise ValueError("invalid_period")
        date.fromisoformat(start)
        seen = set()
        result = bs.query_all_stock(day=start)
        if result.error_code == "0" and result.day != start:
            raise ValueError("identity")
        for row in _rows(result):
            code = row["code"].upper()
            if not re.fullmatch(r"(SH|SZ)[.][0-9]{6}", code):
                continue
            if code in seen:
                raise ValueError("identity")
            seen.add(code)
            if row["tradeStatus"] in ("0", "1"):
                yield {
                    "security_id": code,
                    "trade_date": start,
                    "suspended": row["tradeStatus"] == "0",
                }
        return
    code = symbol.lower()
    if ds == "历史成分":
        yield from _members(bs, symbol, date.fromisoformat(end))
        return
    if ds == "公司行动":
        yield from _dividends(bs, symbol, date.fromisoformat(start), date.fromisoformat(end))
        return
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
    for r in _rows(result):
        if code and r["code"] != code:
            raise ValueError("identity")
        if ds == "证券":
            exchange = r["code"][:2].upper()
            if (exchange in ("SH", "SZ") and market in ("", exchange)
                    and re.fullmatch(r"(sh|sz)[.][0-9]{6}", r["code"]) and r["type"] == "1"):
                listed = date.fromisoformat(r["ipoDate"]) if r["ipoDate"] else None
                delisted = date.fromisoformat(r["outDate"]) if r["outDate"] else None
                if listed and delisted and listed > delisted:
                    raise ValueError("invalid_listing_dates")
                yield {
                    "security_id": r["code"].upper(),
                    "exchange": exchange,
                    "code": r["code"][3:],
                    "name": r["code_name"],
                    "valid_from": end,
                    "list_date": listed.isoformat() if listed else None,
                    "delist_date": delisted.isoformat() if delisted else None,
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
                if str(exc) == "incomplete":
                    raise SystemExit(43) from exc
                raise
        finally:
            bs.logout()
    print(json.dumps(rows))

"""Tushare Pro 按接口取数与自动择源。只向固定 HTTPS 地址提交凭据，所有请求经任务守卫。"""

import re
from datetime import date, timedelta
from decimal import Decimal

from .feeds_ext import CORE_INDICES

APIS = {
    "日线": "daily",
    "资金分档": "moneyflow",
    "证券": "stock_basic",
    "日历": "trade_cal",
    "估值": "daily_basic",
    "复权因子": "adj_factor",
    "股东户数": "stk_holdernumber",
    "指数": "index_daily",
}
MARKETS = {ds: "SH SZ" if ds in {"日历", "指数"} else "SH SZ BJ" for ds in APIS}
MARKETS["日线"] += " HK"
BULK = {"资金分档", "日线", "估值", "复权因子"}
PROVIDER = "tushare_pro"


def enabled(db):
    """仅检查是否配置且未停用。预览与诊断不读取凭据内容。"""
    if db is None:
        return False
    return bool(
        db.execute(
            """SELECT 1 FROM provider_secret, collection_sources
           WHERE name=%s AND NOT (COALESCE(options->'disabled','[]'::jsonb) ? %s)""",
            (PROVIDER, PROVIDER),
        ).fetchone()
    )


def interface(dataset, market):
    """港股日线有独立的额度和成交单位。"""
    return "hk_daily" if dataset == "日线" and market == "HK" else APIS.get(dataset)


FIELDS = {
    "资金分档": "ts_code,trade_date,buy_sm_amount,sell_sm_amount,buy_md_amount,sell_md_amount,buy_lg_amount,sell_lg_amount,buy_elg_amount,sell_elg_amount",
    "日线": "ts_code,trade_date,open,high,low,close,vol,amount",
    "证券": "ts_code,symbol,name,market,exchange,list_date,list_status",
    "日历": "exchange,cal_date,is_open,pretrade_date",
    "估值": "ts_code,trade_date,pe_ttm,pb,ps_ttm,dv_ttm,total_mv,circ_mv",
    "复权因子": "ts_code,trade_date,adj_factor",
    "股东户数": "ts_code,ann_date,end_date,holder_num",
    "指数": "ts_code,trade_date,open,high,low,close,pre_close,amount",
}
EXCHANGES = {"SH": "SSE", "SZ": "SZSE", "BJ": "BSE"}


class Limited(ValueError):
    """仅保留冷却秒数，不携带平台正文。"""

    def __init__(self, seconds: int):
        super().__init__("rate_limited")
        self.seconds = seconds


def pace_key(provider: str, dataset: str, market=None) -> str:
    """日线沿用原有探测时隙，额外接口分别记账。"""
    api = interface(dataset, market)
    if provider == PROVIDER and api and api != "daily":
        return f"{provider}:{api}"
    return provider


def _query(call, token, ds, params, market=None, *, lifetime=False):
    result = call(
        "https://api.tushare.pro",
        json={
            "api_name": interface(ds, market),
            "token": token,
            "params": params,
            "fields": FIELDS[ds]
            + (",pre_close,pct_chg" if ds == "日线" and market != "HK" else "")
            + (",delist_date" if lifetime else ""),
        },
    ).json()
    if result["code"] != 0:
        msg = str(result.get("msg", ""))
        # 同一个 40203 既用于权限不足也用于频次限制，不能按状态码统一判定。
        if any(
            word in msg
            for word in ("频率超限", "频次超限", "每分钟最多访问", "访问频率过高")
        ):
            raise Limited(
                86400 if "天" in msg or "/日" in msg else 3600 if "小时" in msg else 60
            )
        raise ValueError("source_rejected")
    data = result["data"]
    if data.get("has_more"):
        raise ValueError("incomplete")
    fields = data["fields"]
    if len(set(fields)) != len(fields):
        raise ValueError("invalid_response")
    expected = set(params["ts_code"].split(",")) if "ts_code" in params else None
    for values in data["items"]:
        row = dict(zip(fields, values, strict=True))
        if expected is not None and row["ts_code"] not in expected:
            raise ValueError("identity")
        yield row


def _scaled(value, multiplier):
    return None if value is None else str(Decimal(str(value)) * multiplier)


def _day(value):
    return date.fromisoformat(value).isoformat()


def _stock(ds, symbol, row, end):
    """仅投影字典字段，区分公告日、截止日及不同供应商的因子基准。"""
    if ds == "股东户数":
        return {
            "security_id": symbol,
            "as_of_date": _day(row["end_date"]),
            "holders": row["holder_num"],
            "filing_date": _day(row["ann_date"]),
        }
    base = {"security_id": symbol, "trade_date": _day(row["trade_date"])}
    if ds == "资金分档":
        # 主力只合并大单和超大单。net_mf_amount 不是这两档的和，不能替代。
        amounts = {}
        for key, label in (
            ("sm", "小单"),
            ("md", "中单"),
            ("lg", "大单"),
            ("elg", "超大单"),
        ):
            value = Decimal(str(row[f"buy_{key}_amount"])) - Decimal(
                str(row[f"sell_{key}_amount"])
            )
            if not value.is_finite():
                raise ValueError("invalid_response")
            amounts[label] = value * 10000
        amounts["主力"] = amounts["大单"] + amounts["超大单"]
        return [
            dict(**base, bucket=k, net=str(v), rule="Tushare 主动买卖按成交额分档")
            for k, v in amounts.items()
        ]
    if ds == "估值":
        return dict(
            **base,
            basis="TTM/MRQ",
            pe=row["pe_ttm"],
            pb=row["pb"],
            ps=row["ps_ttm"],
            dividend_yield=_scaled(row["dv_ttm"], Decimal("0.01")),
            market_cap=_scaled(row["total_mv"], 10000),
            float_cap=_scaled(row["circ_mv"], 10000),
        )
    if ds == "复权因子":
        factor = Decimal(str(row["adj_factor"]))
        if not factor.is_finite() or factor <= 0:
            raise ValueError("invalid_response")
        return dict(
            **base, method="tushare_adj_factor", base_date=str(end), factor=str(factor)
        )
    hk = symbol.startswith("HK.")
    return dict(
        **base,
        open=row["open"],
        high=row["high"],
        low=row["low"],
        close=row["close"],
        previous_close=row.get("pre_close"),
        change_pct=_scaled(row.get("pct_chg"), Decimal("0.01")),
        raw_volume=row["vol"],
        volume_unit="share" if hk else "lot_100",
        volume=_scaled(row["vol"], 1 if hk else 100),
        amount=_scaled(row["amount"], 1 if hk else 1000),
        adjust="none",
    )


def daily_range(call, token, symbols, start, end):
    """一次读取多只 A 股日线。整批验证后返回按日期分组的行情，缺行交给原补缺流程。"""
    if (
        not symbols
        or start > end
        or any(not re.fullmatch(r"(SH|SZ|BJ)\.[0-9]{6}", s) for s in symbols)
    ):
        raise ValueError("identity")
    params = {
        "ts_code": ",".join(s[3:] + "." + s[:2] for s in symbols),
        "start_date": start.strftime("%Y%m%d"),
        "end_date": end.strftime("%Y%m%d"),
    }
    days = {}
    for row in _query(call, token, "日线", params):
        code = row["ts_code"]
        symbol = code[-2:] + "." + code[:6]
        day = date.fromisoformat(row["trade_date"])
        if not start <= day <= end or symbol in days.setdefault(day, {}):
            raise ValueError("identity")
        try:
            days[day][symbol] = _stock("日线", symbol, row, end)
        except (KeyError, TypeError, ValueError, ArithmeticError):
            days[day][symbol] = None
    return days


def snapshot(call, token, ds, day):
    """一次读取沪深京同日截面。只在任务内缓存，由采集引擎逐批选出授权证券。"""
    if ds not in BULK:
        raise ValueError("unsupported_source")
    rows = {}
    for row in _query(call, token, ds, {"trade_date": day.strftime("%Y%m%d")}):
        code = row["ts_code"]
        if not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", code) or _day(
            row["trade_date"]
        ) != str(day):
            raise ValueError("identity")
        symbol = code[-2:] + "." + code[:6]
        if symbol in rows:
            raise ValueError("identity")
        try:
            rows[symbol] = _stock(ds, symbol, row, day)
        except (KeyError, TypeError, ValueError, ArithmeticError):
            # 坏行与缺行一样由该股的备用来源补齐。禁止重复代码覆盖前一行。
            rows[symbol] = None
    return rows


def extract(call, ds, market, symbols, start, end, cache):
    """按市场和证券取数，拒绝越界身份、截断页、重复交易日和不完整日历。"""
    if market not in MARKETS.get(ds, "").split() or start > end:
        raise ValueError("unsupported_source")
    if any(
        not s.startswith(market + ".")
        or len(s) != (8 if market == "HK" else 9)
        or not s[3:].isdigit()
        for s in symbols
    ):
        raise ValueError("identity")
    token = cache["token"]
    exchange = EXCHANGES.get(market)
    if ds == "证券":
        # stock_basic 低积分账号额度紧张，同次任务只请求一次上市名录。
        if "listings" not in cache:
            rows = {}
            for row in _query(call, token, ds, {"list_status": "L"}):
                code = row["symbol"]
                suffix = row["ts_code"][-2:]
                if (
                    suffix not in EXCHANGES
                    or row["exchange"] != EXCHANGES[suffix]
                    or row["ts_code"] != f"{code}.{suffix}"
                    or row["list_status"] != "L"
                    or row["ts_code"] in rows
                ):
                    raise ValueError("identity")
                rows[row["ts_code"]] = row
            cache["listings"] = rows
        for row in cache["listings"].values():
            if row["exchange"] != exchange:
                continue
            code = row["symbol"]
            yield {
                "security_id": f"{market}.{code}",
                "code": code,
                "exchange": market,
                "name": row["name"],
                "board": row["market"],
                "list_date": _day(row["list_date"]),
                "valid_from": str(end),
                "status": "L",
                "observation_only": True,
            }
        return
    if ds == "股东户数":
        # 该接口的日期过滤是公告日。按代码获取并按截止日筛选，保留最新已披露版本。
        for symbol in symbols:
            current = {}
            for row in _query(call, token, ds, {"ts_code": symbol[3:] + "." + market}):
                item = _stock(ds, symbol, row, end)
                day = item["as_of_date"]
                if (
                    str(start) <= day <= str(end)
                    and item["filing_date"] <= str(end)
                    and (
                        day not in current
                        or item["filing_date"] > current[day]["filing_date"]
                    )
                ):
                    current[day] = item
            yield from current.values()
        return
    first = start
    while first <= end:
        last = min(first + timedelta(days=3653 if ds == "日线" else 3650), end)
        params = {
            "start_date": first.strftime("%Y%m%d"),
            "end_date": last.strftime("%Y%m%d"),
        }
        if ds == "日历":
            seen = set()
            for row in _query(call, token, ds, dict(params, exchange=exchange)):
                day = date.fromisoformat(row["cal_date"])
                if (
                    row["exchange"] != exchange
                    or not first <= day <= last
                    or day in seen
                ):
                    raise ValueError("identity")
                if str(row["is_open"]) not in ("0", "1"):
                    raise ValueError("invalid_response")
                seen.add(day)
                yield {
                    "exchange": market,
                    "calendar_date": str(day),
                    "is_open": str(row["is_open"]) == "1",
                    "timezone": "Asia/Shanghai",
                    "prev_trade_date": _day(row["pretrade_date"])
                    if row.get("pretrade_date")
                    else None,
                }
            if len(seen) != (last - first).days + 1:
                raise ValueError("incomplete")
        else:
            targets = (
                [
                    (sid, name)
                    for _, sid, name in CORE_INDICES[market]
                    if not symbols or sid in symbols
                ]
                if ds == "指数"
                else [(s, None) for s in symbols]
            )
            for symbol, name in targets:
                seen = set()
                for row in _query(
                    call,
                    token,
                    ds,
                    dict(params, ts_code=symbol[3:] + "." + market),
                    market,
                ):
                    day = date.fromisoformat(row["trade_date"])
                    if day in seen or not first <= day <= last:
                        raise ValueError("invalid_period")
                    seen.add(day)
                    if ds == "指数":
                        yield {
                            "index_id": symbol,
                            "name": name,
                            "trade_date": str(day),
                            "return_type": "price",
                            "open": row["open"],
                            "close": row["close"],
                            "high": row["high"],
                            "low": row["low"],
                            "prev_close": row["pre_close"],
                            "amount": _scaled(row["amount"], 1000),
                        }
                    else:
                        projected = _stock(ds, symbol, row, end)
                        if ds == "资金分档":
                            yield from projected
                        else:
                            yield projected
                if ds == "指数" and not seen:
                    raise ValueError("incomplete")
        first = last + timedelta(days=1)

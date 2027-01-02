"""东财事件按日期分页。个股报表限定证券，公共榜单按市场拆分。"""

import json
from collections.abc import Iterator
from datetime import date
from decimal import Decimal

URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
STOCK_FILTERS = {
    "大宗交易": "SECURITY_CODE",
    "回购": "DIM_SCODE",
    "股份解禁": "SECURITY_CODE",
    "股东增减持": "SECURITY_CODE",
}
# 同一数据集可能需要读多张报表。排序字段首列同时用于日期过滤。
REPORTS = {
    "回购": [("RPTA_WEB_GETHGLIST_NEW", "DIM_TRADEDATE,DIM_SCODE,REPURCODE")],
    "股份解禁": [("RPT_LIFT_STAGE", "FREE_DATE,SECURITY_CODE,CURRENT_FREE_SHARES")],
    "股东增减持": [("RPT_SHARE_HOLDER_INCREASE", "END_DATE,SECURITY_CODE,EITIME")],
    "大宗交易": [("RPT_DATA_BLOCKTRADE", "TRADE_DATE,SECURITY_CODE")],
    "龙虎榜": [("RPT_DAILYBILLBOARD_DETAILSNEW", "TRADE_DATE,SECURITY_CODE")],
    "席位": [
        ("RPT_BILLBOARD_DAILYDETAILSBUY", "TRADE_DATE,BUY,TRADE_ID"),
        ("RPT_BILLBOARD_DAILYDETAILSSELL", "TRADE_DATE,SELL,TRADE_ID"),
    ],
}


def _pages(call, report: str, sort: str, start: date, end: date, stock_filter: str) -> Iterator[dict]:
    """按声明页数读完一段。空首段只接受明确的无记录响应，中途缺页拒绝整段。"""
    col = sort.split(",")[0]
    where = f"({col}>='{start}')({col}<='{end}'){stock_filter}"
    if report == "RPT_DATA_BLOCKTRADE":
        where += "(SECURITY_TYPE_WEB=1)"
    page = pages = 1
    count = None
    received = 0
    while page <= pages:
        payload = call(
            URL,
            params={
                "reportName": report,
                "columns": "ALL",
                "filter": where,
                "pageNumber": page,
                "pageSize": 500,
                "sortColumns": sort,
                "sortTypes": ",".join(["-1"] * len(sort.split(","))),
                "source": "WEB",
                "client": "WEB",
            },
        ).json()
        result = payload.get("result")
        if page == 1 and not result and str(payload.get("code")) == "9201":
            return
        if not result or payload.get("success") is False:
            raise ValueError("incomplete")
        rows = result.get("data")
        if page == 1:
            pages = int(result["pages"])
            count = result.get("count")
            if rows == [] and pages in (0, 1) and count == 0:
                return
        if not rows or pages < 1 or pages > 1000 or int(result["pages"]) != pages:
            raise ValueError("incomplete")
        received += len(rows)
        yield from rows
        page += 1
    if count is not None and received != int(count):
        raise ValueError("incomplete")


def _shares(value):
    """解禁与股东变动报表以万股计量，入库统一为股。"""
    return None if value in (None, "", "-", "--") else str(Decimal(str(value)) * 10000)


def _symbol(row: dict) -> str:
    """回购及持股变动报表可能仅提供六位代码，优先使用来源交易所。"""
    code = str(row.get("SECURITY_CODE") or row.get("DIM_SCODE") or "")
    if len(code) != 6 or not code.isdecimal():
        raise ValueError("identity")
    if row.get("SECUCODE"):
        actual, exchange = row["SECUCODE"].split(".")
        if actual != code:
            raise ValueError("identity")
    elif code.startswith("6"):
        exchange = "SH"
    elif code.startswith(("0", "3")):
        exchange = "SZ"
    elif code.startswith(("4", "8", "92")):
        exchange = "BJ"
    else:
        raise ValueError("identity")
    return f"{exchange}.{code}"


def collect(
    call, ds: str, markets: list[str], start: date, end: date, stock: str | None = None
) -> Iterator[dict]:
    """逐行输出支持市场的事件，保持既有事件键和同日重复大宗交易序号。"""
    stock_filter = ""
    if ds in STOCK_FILTERS:
        market, _, code = (stock or "").partition(".")
        if market not in markets or len(code) != 6 or not code.isdecimal():
            raise ValueError("identity")
        stock_filter = f'({STOCK_FILTERS[ds]}="{code}")'
    for report, sort in REPORTS[ds]:
        counters: dict[str, int] = {}
        for row in _pages(call, report, sort, start, end, stock_filter):
            symbol = _symbol(row)
            if (stock and symbol != stock) or symbol.split(".")[0] not in markets:
                continue
            day = str(row[sort.split(",")[0]])[:10]
            if not str(start) <= day <= str(end):
                raise ValueError("incomplete")
            base = {"security_id": symbol, "trade_date": day}
            if ds == "股份解禁":
                yield {
                    "security_id": symbol,
                    "document_id": f"{symbol}/{day}/{row.get('FREE_SHARES_TYPE') or '解禁'}",
                    "unlock_date": day,
                    "lock_type": row.get("FREE_SHARES_TYPE"),
                    "planned_shares": _shares(row.get("ABLE_FREE_SHARES")),
                    "actual_shares": _shares(row.get("CURRENT_FREE_SHARES")),
                    "ratio": row.get("TOTAL_RATIO"),
                }
            elif ds == "股东增减持":
                holder = str(row.get("HOLDER_NAME") or "股东")
                yield {
                    "security_id": symbol,
                    "event_id": f"{symbol}/{day}/{holder}/{row.get('CHANGE_NUM') or ''}",
                    "holder": holder,
                    "start_date": str(row["START_DATE"])[:10] if row.get("START_DATE") else None,
                    "filing_date": row.get("NOTICE_DATE"),
                    "end_date": day,
                    "side": row.get("DIRECTION"),
                    "shares": _shares(row.get("CHANGE_NUM")),
                    "avg_price": row.get("TRADE_AVERAGE_PRICE"),
                    "ratio_after": _ratio(row.get("HOLD_RATIO")),
                }
            elif ds == "回购":
                yield {
                    **base,
                    "document_id": f"{symbol}/{day}/{row.get('REPURPROGRESS') or '回购'}",
                    "shares": row.get("REPURNUM"),
                    "high": row.get("REPURPRICECAP1"),
                    "low": row.get("REPURPRICELOWER1"),
                    "amount": row.get("REPURAMOUNT"),
                }
            elif ds == "大宗交易":
                values = {
                    **base,
                    "price": row["DEAL_PRICE"],
                    "shares": row["DEAL_VOLUME"],
                    "amount": row["DEAL_AMT"],
                    "buyer": row.get("BUYER_NAME"),
                    "seller": row.get("SELLER_NAME"),
                }
                key = json.dumps(values, sort_keys=True)
                counters[key] = counters.get(key, 0) + 1
                yield {**values, "trade_id": key + "#" + str(counters[key])}
            elif ds == "席位":
                event = f"{symbol}/{day}/{row.get('EXPLANATION') or '龙虎榜'}"
                counters[event] = counters.get(event, 0) + 1
                yield {
                    **base,
                    "event_id": event,
                    "side": "buy" if report.endswith("BUY") else "sell",
                    "rank": counters[event],
                    "dept_code": str(row.get("OPERATEDEPT_CODE") or ""),
                    "dept_name": row.get("OPERATEDEPT_NAME"),
                    "dept_code_old": row.get("OPERATEDEPT_CODE_OLD"),
                    "trade_id": row.get("TRADE_ID"),
                    "reason_code": row.get("CHANGE_TYPE"),
                    "accum_volume": row.get("ACCUM_VOLUME"),
                    # 三日概率是百分数，买卖占比已经是小数。保留来源统计，不用于历史预测。
                    "rise_probability_3day": _ratio(row.get("RISE_PROBABILITY_3DAY")),
                    "total_buyer_salestimes_3day": row.get("TOTAL_BUYER_SALESTIMES_3DAY"),
                    "buy": row.get("BUY"),
                    "sell": row.get("SELL"),
                    "net": row.get("NET"),
                    "buy_share": row.get("TOTAL_BUYRIO"),
                    "sell_share": row.get("TOTAL_SELLRIO"),
                }
            else:
                reason = row["EXPLANATION"]
                yield {
                    **base,
                    "event_id": f"{symbol}/{day}/{reason}",
                    "reason": reason,
                    "close": row["CLOSE_PRICE"],
                    "change_pct": _ratio(row["CHANGE_RATE"]),
                    "turnover": _ratio(row["TURNOVERRATE"]),
                    "buy": row["BILLBOARD_BUY_AMT"],
                    "sell": row["BILLBOARD_SELL_AMT"],
                    "net": row["BILLBOARD_NET_AMT"],
                    "amount": row["ACCUM_AMOUNT"],
                    "float_cap": row.get("FREE_MARKET_CAP"),
                }


def _ratio(value):
    return None if value in (None, "", "-", "--") else str(Decimal(str(value)) / 100)

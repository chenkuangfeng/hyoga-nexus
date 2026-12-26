"""基于公开 HTTP 接口的扩展联网采集适配器（参照 AKShare 与 TradingAgents-astock 逻辑重写）。"""

from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime
from decimal import Decimal

from ..market.windows import ZONE

# 核心基准指数（按所属市场分组，与东财 secid 一致）。
CORE_INDICES = {
    "SH": [
        ("1.000001", "SH.000001", "上证指数"),
        ("1.000300", "SH.000300", "沪深300"),
        ("1.000905", "SH.000905", "中证500"),
        ("1.000852", "SH.000852", "中证1000"),
        ("1.000688", "SH.000688", "科创50"),
    ],
    "SZ": [
        ("0.399001", "SZ.399001", "深证成指"),
        ("0.399006", "SZ.399006", "创业板指"),
    ],
    "HK": [
        ("100.HSI", "HK.HSI", "恒生指数"),
        ("124.HSTECH", "HK.HSTECH", "恒生科技指数"),
    ],
}

MARKET_LIST_FS = {
    "SH": "m:1+t:2,m:1+t:23",
    "SZ": "m:0+t:6,m:0+t:80",
    "BJ": "m:0+t:81+s:2048",
    "HK": "m:128+t:3,m:128+t:4,m:128+t:1,m:128+t:2",
}

CONNECT_FS = {
    "SH": ("SH_NORTH", "b:BK0707"),
    "SZ": ("SZ_NORTH", "b:BK0804"),
    "HK": ("HK_SOUTH", "b:MK0144"),
}

MACRO_REPORTS = [
    ("CN_CPI_YOY", "RPT_ECONOMY_CPI", "REPORT_DATE", "NATIONAL_SAME", "M", "%"),
    ("CN_PMI_MFG", "RPT_ECONOMY_PMI", "REPORT_DATE", "MAKE_INDEX", "M", "点"),
    ("CN_GDP_YOY", "RPT_ECONOMY_GDP", "REPORT_DATE", "DOMESTICL_PRODUCT_BASE", "Q", "%"),
]

RISK_KEYWORDS = ("处罚", "立案", "警示", "退市", "违规", "诉讼", "仲裁", "冻结", "ST")


def _day(value) -> str:
    return str(value).split(" ")[0][:10]


def _ratio(value):
    return None if value in (None, "", "-", "--") else str(Decimal(str(value)) / 100)


def _secucode(symbol: str) -> str:
    mkt, code = symbol.split(".")
    return f"{code}.{mkt}"


def _market_prefix(code: str, fallback: str = "SH") -> str:
    if len(code) == 5:
        return "HK"
    if code.startswith("6"):
        return "SH"
    if code.startswith(("0", "3")):
        return "SZ"
    if code.startswith(("4", "8", "9")):
        return "BJ"
    return fallback


def _em_pages(call, url: str, params: dict, max_pages: int = 20):
    """通用东方财富数据中心分页拉取器。"""
    page = 1
    while page <= max_pages:
        payload = {**params, "pageNumber": page}
        res = call(url, params=payload).json().get("result")
        if not res or not res.get("data"):
            break
        yield from res["data"]
        if page >= int(res.get("pages") or 1):
            break
        page += 1


def eastmoney_ext(call, ds, market, symbols, start, end, cache):
    """东方财富扩展公开数据集适配器。"""
    now_iso = datetime.now(ZONE).isoformat()
    dc_web = "https://datacenter-web.eastmoney.com/api/data/v1/get"
    dc_sec = "https://datacenter.eastmoney.com/securities/api/data/v1/get"

    if ds == "板块目录":
        for group_type, fs in (("industry", "m:90+t:2+f:!50"), ("concept", "m:90+t:3+f:!50")):
            data = call(
                "https://17.push2.eastmoney.com/api/qt/clist/get",
                params={
                    "pn": 1,
                    "pz": 500,
                    "po": 1,
                    "np": 1,
                    "fltt": 2,
                    "invt": 2,
                    "fid": "f3",
                    "fs": fs,
                    "fields": "f12,f14",
                },
            ).json().get("data") or {}
            for row in data.get("diff") or []:
                yield {
                    "group_id": str(row["f12"]),
                    "valid_from": str(end),
                    "taxonomy": "eastmoney",
                    "group_type": group_type,
                    "name": row.get("f14"),
                }
        return

    if ds == "互联互通资格":
        channel, fs = CONNECT_FS[market]
        data = call(
            "https://33.push2.eastmoney.com/api/qt/clist/get",
            params={
                "pn": 1,
                "pz": 2000,
                "po": 1,
                "np": 1,
                "fltt": 2,
                "invt": 2,
                "fid": "f12",
                "fs": fs,
                "fields": "f12,f14",
            },
        ).json().get("data") or {}
        for row in data.get("diff") or []:
            code = str(row["f12"])
            if market == "HK" and len(code) != 5:
                continue
            if market != "HK" and len(code) != 6:
                continue
            yield {
                "security_id": f"{market}.{code}",
                "channel": channel,
                "valid_from": str(end),
                "sell_only": False,
            }
        return

    if ds == "指数":
        for secid, index_id, name in CORE_INDICES.get(market, []):
            result = call(
                "https://push2his.eastmoney.com/api/qt/stock/kline/get",
                params={
                    "secid": secid,
                    "beg": start.strftime("%Y%m%d"),
                    "end": end.strftime("%Y%m%d"),
                    "klt": 101,
                    "fqt": 0,
                    "lmt": 10000,
                    "fields1": "f1,f2,f3,f4,f5,f6",
                    "fields2": "f51,f52,f53,f54,f55,f56,f57",
                },
            ).json().get("data") or {}
            for line in result.get("klines") or []:
                p = line.split(",")
                yield {
                    "index_id": index_id,
                    "trade_date": _day(p[0]),
                    "name": result.get("name") or name,
                    "return_type": "price",
                    "open": p[1],
                    "close": p[2],
                    "high": p[3],
                    "low": p[4],
                    "amount": p[6] if len(p) > 6 else None,
                }
        return

    if ds == "市场汇总":
        fs = MARKET_LIST_FS[market]
        total = up = down = flat = suspended = 0
        amount = Decimal(0)
        page = 1
        while page <= 25:
            data = call(
                "https://push2.eastmoney.com/api/qt/clist/get",
                params={
                    "pn": page,
                    "pz": 500,
                    "po": 1,
                    "np": 1,
                    "fltt": 2,
                    "invt": 2,
                    "fid": "f12",
                    "fs": fs,
                    "fields": "f2,f3,f6,f12",
                },
            ).json().get("data") or {}
            rows = data.get("diff") or []
            if not rows:
                break
            for row in rows:
                total += 1
                pct = row.get("f3")
                amt = row.get("f6")
                if pct in (None, "-", "--") or row.get("f2") in (None, "-", "--"):
                    suspended += 1
                else:
                    val = Decimal(str(pct))
                    if val > 0:
                        up += 1
                    elif val < 0:
                        down += 1
                    else:
                        flat += 1
                if amt not in (None, "-", "--"):
                    amount += Decimal(str(amt))
            if total >= int(data.get("total") or 0):
                break
            page += 1
        yield {
            "universe_id": f"{market}_ALL",
            "trade_date": str(end),
            "total": total,
            "up": up,
            "down": down,
            "flat": flat,
            "suspended": suspended,
            "unknown": 0,
            "amount": str(amount),
            "method": "eastmoney_clist_snapshot",
        }
        return

    if ds == "席位":
        # 先拉取日期区间内上榜事件，再按事件抓取买卖前五营业部明细。
        where = f"(TRADE_DATE>='{start}')(TRADE_DATE<='{end}')"
        for side, report_name in (
            ("buy", "RPT_BILLBOARD_DAILYDETAILSBUY"),
            ("sell", "RPT_BILLBOARD_DAILYDETAILSSELL"),
        ):
            ranks: dict[str, int] = {}
            for row in _em_pages(
                call,
                dc_web,
                {
                    "reportName": report_name,
                    "columns": "ALL",
                    "filter": where,
                    "pageSize": 500,
                    "sortColumns": "TRADE_DATE,BUY" if side == "buy" else "TRADE_DATE,SELL",
                    "sortTypes": "-1,-1",
                    "source": "WEB",
                    "client": "WEB",
                },
                max_pages=10,
            ):
                secucode = str(row.get("SECUCODE") or "")
                code = str(row.get("SECURITY_CODE") or "")
                if secucode and not secucode.endswith("." + market):
                    continue
                if not secucode and _market_prefix(code, market) != market:
                    continue
                sid = f"{market}.{code}"
                tdate = _day(row["TRADE_DATE"])
                reason = str(row.get("EXPLANATION") or "龙虎榜")
                event_id = f"{sid}/{tdate}/{reason}"
                ranks[event_id] = ranks.get(event_id, 0) + 1
                yield {
                    "security_id": sid,
                    "trade_date": tdate,
                    "event_id": event_id,
                    "side": side,
                    "rank": ranks[event_id],
                    "dept_code": str(row.get("OPERATEDEPT_CODE") or ""),
                    "dept_name": row.get("OPERATEDEPT_NAME"),
                    "buy": row.get("BUY"),
                    "sell": row.get("SELL"),
                    "net": row.get("NET"),
                    "buy_share": _ratio(row.get("TOTAL_BUYRIO")),
                    "sell_share": _ratio(row.get("TOTAL_SELLRIO")),
                }
        return

    if ds == "热榜":
        data = call(
            "https://emappdata.eastmoney.com/stockrank/getAllCurrentList",
            json={
                "appId": "appId01",
                "globalId": "786e4c21-70dc-435a-93bb-38",
                "marketType": "",
                "pageNo": 1,
                "pageSize": 100,
            },
        ).json().get("data") or []
        for row in data:
            sc = str(row.get("sc") or "")
            if len(sc) < 8:
                continue
            mkt, code = sc[:2].upper(), sc[2:]
            if mkt != market:
                continue
            yield {
                "list_id": f"eastmoney_hot_{market}",
                "snapshot_at": now_iso,
                "rank": int(row["rk"]),
                "object_type": "stock",
                "object_id": f"{mkt}.{code}",
                "security_id": f"{mkt}.{code}",
                "rank_change": row.get("rc"),
            }
        return

    if ds == "南向汇总":
        for mtype, channel in (("002", "SH_SOUTH"), ("004", "SZ_SOUTH"), ("006", "ALL_SOUTH")):
            for row in _em_pages(
                call,
                dc_web,
                {
                    "reportName": "RPT_MUTUAL_DEAL_HISTORY",
                    "columns": "ALL",
                    "filter": f'(MUTUAL_TYPE="{mtype}")(TRADE_DATE>=\'{start}\')(TRADE_DATE<=\'{end}\')',
                    "pageSize": 500,
                    "sortColumns": "TRADE_DATE",
                    "sortTypes": "-1",
                    "source": "WEB",
                    "client": "WEB",
                },
                max_pages=10,
            ):
                yield {
                    "channel": channel,
                    "trade_date": _day(row["TRADE_DATE"]),
                    "buy": row.get("BUY_AMT"),
                    "sell": row.get("SELL_AMT"),
                    "net": row.get("NET_DEAL_AMT"),
                }
        return

    if ds == "宏观发布":
        for series_id, report_name, date_col, val_col, freq, unit in MACRO_REPORTS:
            for row in _em_pages(
                call,
                dc_web,
                {
                    "reportName": report_name,
                    "columns": "ALL",
                    "pageSize": 200,
                    "sortColumns": date_col,
                    "sortTypes": "-1",
                    "source": "WEB",
                    "client": "WEB",
                },
                max_pages=3,
            ):
                raw_date = row.get(date_col)
                if not raw_date or row.get(val_col) in (None, "", "-", "--"):
                    continue
                d = _day(raw_date)
                yield {
                    "series_id": series_id,
                    "period": d[:7],
                    "vintage_at": f"{d}T09:30:00+08:00",
                    "region": "CN",
                    "frequency": freq,
                    "value": row[val_col],
                    "unit": unit,
                }
        return

    # 以下为逐只自选股数据集
    for symbol in symbols:
        code = symbol.split(".")[1]
        secucode = _secucode(symbol)

        if ds == "股本":
            for row in _em_pages(
                call,
                dc_sec,
                {
                    "reportName": "RPT_F10_EH_EQUITY",
                    "columns": "SECUCODE,SECURITY_CODE,END_DATE,TOTAL_SHARES,UNLIMITED_SHARES,FREE_SHARES,CHANGE_REASON",
                    "filter": f'(SECUCODE="{secucode}")',
                    "pageSize": 500,
                    "sortColumns": "END_DATE",
                    "sortTypes": "-1",
                    "source": "HSF10",
                    "client": "PC",
                },
                max_pages=5,
            ):
                yield {
                    "security_id": symbol,
                    "effective_date": _day(row["END_DATE"]),
                    "total_shares": row.get("TOTAL_SHARES"),
                    "tradable_shares": row.get("UNLIMITED_SHARES"),
                    "free_float": row.get("FREE_SHARES"),
                }
            continue

        if ds == "两融":
            for row in _em_pages(
                call,
                dc_web,
                {
                    "reportName": "RPTA_WEB_RZRQ_GGMX",
                    "columns": "ALL",
                    "filter": f'(SCODE="{code}")(DATE>=\'{start}\')(DATE<=\'{end}\')',
                    "pageSize": 500,
                    "sortColumns": "DATE",
                    "sortTypes": "-1",
                    "source": "WEB",
                    "client": "WEB",
                },
                max_pages=10,
            ):
                yield {
                    "security_id": symbol,
                    "trade_date": _day(row["DATE"]),
                    "margin_balance": row.get("RZYE"),
                    "margin_buy": row.get("RZMRE"),
                    "short_balance": row.get("RQYL"),
                    "short_sale": row.get("RQMCL"),
                    "total": row.get("RZRQYE"),
                }
            continue

        if ds == "南向持股":
            for row in _em_pages(
                call,
                dc_web,
                {
                    "reportName": "RPT_MUTUAL_HOLD_DET",
                    "columns": "ALL",
                    "filter": f'(SECURITY_CODE="{code}")(HOLD_DATE>=\'{start}\')(HOLD_DATE<=\'{end}\')',
                    "pageSize": 500,
                    "sortColumns": "HOLD_DATE",
                    "sortTypes": "-1",
                    "source": "WEB",
                    "client": "WEB",
                },
                max_pages=10,
            ):
                yield {
                    "security_id": symbol,
                    "holding_date": _day(row["HOLD_DATE"]),
                    "channel": str(row.get("MUTUAL_TYPE") or "SOUTH"),
                    "holding": row.get("HOLD_NUM"),
                    "ratio": _ratio(row.get("HOLD_SHARES_RATIO")),
                }
            continue

        if ds == "估值":
            for row in _em_pages(
                call,
                dc_web,
                {
                    "reportName": "RPT_VALUEANALYSIS_DET",
                    "columns": "ALL",
                    "filter": f'(SECURITY_CODE="{code}")(TRADE_DATE>=\'{start}\')(TRADE_DATE<=\'{end}\')',
                    "pageSize": 500,
                    "sortColumns": "TRADE_DATE",
                    "sortTypes": "-1",
                    "source": "WEB",
                    "client": "WEB",
                },
                max_pages=10,
            ):
                yield {
                    "security_id": symbol,
                    "trade_date": _day(row["TRADE_DATE"]),
                    "basis": "TTM/MRQ",
                    "pe": row.get("PE_TTM"),
                    "pb": row.get("PB_MRQ"),
                    "ps": row.get("PS_TTM"),
                    "pcf_ttm": row.get("PCF_OCF_TTM"),
                    "market_cap": row.get("TOTAL_MARKET_CAP"),
                }
            continue

        if ds == "指标":
            res = call(
                "https://datacenter.eastmoney.com/securities/api/data/get",
                params={
                    "type": "RPT_F10_FINANCE_MAINFINADATA",
                    "sty": "APP_F10_MAINFINADATA",
                    "filter": f'(SECUCODE="{secucode}")',
                    "p": 1,
                    "ps": 200,
                    "sr": -1,
                    "st": "REPORT_DATE",
                    "source": "HSF10",
                    "client": "PC",
                },
            ).json().get("result") or {}
            for row in res.get("data") or []:
                yield {
                    "security_id": symbol,
                    "report_period": _day(row["REPORT_DATE"]),
                    "basis": str(row.get("REPORT_TYPE") or "报告期"),
                    "roe": _ratio(row.get("ROEJQ")),
                    "roa": _ratio(row.get("ZZCJLL")),
                    "gross_margin": _ratio(row.get("XSMLL")),
                    "net_margin": _ratio(row.get("XSJLL")),
                    "revenue_yoy": _ratio(row.get("TOTALOPERATEREVETZ")),
                    "profit_yoy": _ratio(row.get("PARENTNETPROFITTZ")),
                    "eps": row.get("EPSJB"),
                    "bvps": row.get("BPS"),
                }
            continue

        if ds == "预告快报":
            for kind, rpt, date_col in (
                ("预告", "RPT_PUBLIC_OP_NEWPREDICT", "NOTICE_DATE"),
                ("快报", "RPT_FCI_PERFORMANCEE", "UPDATE_DATE"),
            ):
                for row in _em_pages(
                    call,
                    dc_sec if kind == "预告" else dc_web,
                    {
                        "reportName": rpt,
                        "columns": "ALL",
                        "filter": f'(SECURITY_CODE="{code}")',
                        "pageSize": 200,
                        "sortColumns": date_col,
                        "sortTypes": "-1",
                        "source": "WEB",
                        "client": "WEB",
                    },
                    max_pages=5,
                ):
                    rdate = _day(row.get("REPORT_DATE") or row.get(date_col))
                    metric = str(row.get("PREDICT_FINANCE") or "归母净利润")
                    yield {
                        "security_id": symbol,
                        "document_id": f"{symbol}/{rdate}/{kind}/{metric}",
                        "metric": metric,
                        "report_period": rdate,
                        "type": str(row.get("PREDICT_TYPE") or kind),
                        "lower": row.get("PREDICT_AMT_LOWER"),
                        "upper": row.get("PREDICT_AMT_UPPER"),
                        "actual": row.get("PARENT_NETPROFIT"),
                        "yoy_low": _ratio(row.get("ADD_AMP_LOWER")),
                        "yoy_high": _ratio(row.get("ADD_AMP_UPPER")),
                        "reason": row.get("CHANGE_REASON_EXPLAIN"),
                    }
            continue

        if ds == "分部经营":
            data = call(
                "https://emweb.securities.eastmoney.com/PC_HSF10/BusinessAnalysis/PageAjax",
                params={"code": f"{market}{code}"},
            ).json()
            for row in data.get("zygcfx") or []:
                rdate = _day(row["REPORT_DATE"])
                yield {
                    "security_id": symbol,
                    "report_id": f"{symbol}/{rdate}",
                    "report_period": rdate,
                    "dimension": str(row.get("MAINOP_TYPE") or "分类"),
                    "segment": str(row.get("ITEM_NAME") or "未命名"),
                    "revenue": row.get("MAIN_BUSINESS_INCOME"),
                    "cost": row.get("MAIN_BUSINESS_COST"),
                    "profit": row.get("MAIN_BUSINESS_RPOFIT"),
                }
            continue

        if ds == "回购":
            for row in _em_pages(
                call,
                dc_web,
                {
                    "reportName": "RPTA_WEB_GETHGLIST_NEW",
                    "columns": "ALL",
                    "filter": f'(DIM_SCODE="{code}")',
                    "pageSize": 200,
                    "sortColumns": "UPD",
                    "sortTypes": "-1",
                    "source": "WEB",
                    "client": "WEB",
                },
                max_pages=5,
            ):
                tdate = _day(row.get("DIM_TRADEDATE") or row.get("UPDATEDATE"))
                yield {
                    "security_id": symbol,
                    "document_id": f"{symbol}/{tdate}/{row.get('REPURPROGRESS') or '回购'}",
                    "trade_date": tdate,
                    "shares": row.get("REPURNUM"),
                    "high": row.get("REPURPRICECAP1") or row.get("REPURPRICECAP"),
                    "low": row.get("REPURPRICELOWER1"),
                    "amount": row.get("REPURAMOUNT"),
                }
            continue

        if ds == "股东机构":
            for row in _em_pages(
                call,
                dc_sec,
                {
                    "reportName": "RPT_F10_EH_HOLDERS",
                    "columns": "ALL",
                    "filter": f'(SECUCODE="{secucode}")',
                    "pageSize": 200,
                    "sortColumns": "END_DATE,HOLDER_RANK",
                    "sortTypes": "-1,1",
                    "source": "HSF10",
                    "client": "PC",
                },
                max_pages=5,
            ):
                yield {
                    "security_id": symbol,
                    "report_period": _day(row["END_DATE"]),
                    "list_type": "top10",
                    "rank": int(row["HOLDER_RANK"]),
                    "holder": row.get("HOLDER_NAME"),
                    "type": row.get("HOLDER_TYPE"),
                    "shares": row.get("HOLD_NUM"),
                    "ratio": _ratio(row.get("HOLD_NUM_RATIO")),
                    "change": row.get("CHANGE_SHARES"),
                }
            continue

        if ds == "研报预测":
            res = call(
                "https://reportapi.eastmoney.com/report/list",
                params={
                    "industryCode": "*",
                    "pageSize": 100,
                    "industry": "*",
                    "rating": "*",
                    "ratingChange": "*",
                    "beginTime": str(start),
                    "endTime": str(end),
                    "pageNo": 1,
                    "qType": 0,
                    "code": code,
                },
            ).json()
            for row in res.get("data") or []:
                info_code = str(row.get("infoCode") or "")
                pdate = _day(row.get("publishDate") or end)
                fy = int(str(row.get("predictThisYear") or pdate[:4])[:4])
                yield {
                    "security_id": symbol,
                    "report_id": info_code or f"{symbol}/{pdate}/{row.get('title','')[:24]}",
                    "fiscal_year": fy,
                    "as_of": pdate,
                    "institution": row.get("orgSName"),
                    "analyst": row.get("researcher"),
                    "rating": row.get("emRatingName"),
                    "eps": row.get("predictThisYearEps"),
                }
            continue

        if ds == "股份解禁":
            for row in _em_pages(
                call,
                dc_web,
                {
                    "reportName": "RPT_LIFT_STAGE",
                    "columns": "ALL",
                    "filter": f'(SECURITY_CODE="{code}")',
                    "pageSize": 200,
                    "sortColumns": "FREE_DATE",
                    "sortTypes": "-1",
                    "source": "WEB",
                    "client": "WEB",
                },
                max_pages=5,
            ):
                udate = _day(row["FREE_DATE"])
                yield {
                    "security_id": symbol,
                    "document_id": f"{symbol}/{udate}/{row.get('FREE_SHARES_TYPE') or '解禁'}",
                    "unlock_date": udate,
                    "lock_type": row.get("FREE_SHARES_TYPE"),
                    "planned_shares": row.get("ABLE_FREE_SHARES"),
                    "actual_shares": row.get("CURRENT_FREE_SHARES"),
                    "ratio": _ratio(row.get("TOTAL_RATIO")),
                }
            continue

        if ds == "股份质押":
            for row in _em_pages(
                call,
                dc_web,
                {
                    "reportName": "RPTA_APP_ACCUMDETAILS",
                    "columns": "ALL",
                    "filter": f'(SECURITY_CODE="{code}")',
                    "pageSize": 200,
                    "sortColumns": "NOTICE_DATE",
                    "sortTypes": "-1",
                    "source": "WEB",
                    "client": "WEB",
                },
                max_pages=5,
            ):
                pdate = _day(row.get("PF_START_DATE") or row.get("NOTICE_DATE"))
                holder = str(row.get("HOLDER_NAME") or "股东")
                yield {
                    "security_id": symbol,
                    "event_id": f"{symbol}/{pdate}/{holder}/{row.get('PF_NUM') or ''}",
                    "holder": holder,
                    "pledge_date": pdate,
                    "shares": row.get("PF_NUM"),
                    "ratio": _ratio(row.get("PF_HOLD_RATIO")),
                }
            continue

        if ds == "股东增减持":
            for row in _em_pages(
                call,
                dc_web,
                {
                    "reportName": "RPT_SHARE_HOLDER_INCREASE",
                    "columns": "ALL",
                    "filter": f'(SECURITY_CODE="{code}")',
                    "pageSize": 200,
                    "sortColumns": "END_DATE",
                    "sortTypes": "-1",
                    "source": "WEB",
                    "client": "WEB",
                },
                max_pages=5,
            ):
                edate = _day(row.get("END_DATE") or row.get("NOTICE_DATE"))
                holder = str(row.get("HOLDER_NAME") or "股东")
                yield {
                    "security_id": symbol,
                    "event_id": f"{symbol}/{edate}/{holder}/{row.get('CHANGE_NUM') or ''}",
                    "holder": holder,
                    "start_date": _day(row["START_DATE"]) if row.get("START_DATE") else edate,
                    "end_date": edate,
                    "side": row.get("DIRECTION"),
                    "shares": row.get("CHANGE_NUM"),
                    "avg_price": row.get("AVERAGE_PRICE"),
                    "ratio_after": _ratio(row.get("AFTER_CHANGE_RATIO")),
                }
            continue


def cninfo_ext(call, ds, market, symbols, start, end, cache):
    """巨潮资讯扩展：PDF 文档索引（文件）与风险警示公告筛选（风险事件）。"""
    column = "hke" if market == "HK" else "szse"
    base = "https://www.cninfo.com.cn/new/"
    if column not in cache:
        cache[column] = call(base + f"data/{column}_stock.json").json()["stockList"]
    directory = {}
    for row in cache[column]:
        code = row["code"]
        if row.get("category") != ("港股" if column == "hke" else "A股"):
            continue
        prefix = (
            "HK"
            if column == "hke"
            else "SH"
            if code.startswith("6")
            else "SZ"
            if code.startswith(("0", "3"))
            else "BJ"
        )
        if market == prefix:
            directory[f"{prefix}.{code}"] = row

    for symbol in symbols:
        if symbol not in directory:
            continue
        row = directory[symbol]
        code, org = row["code"], row["orgId"]
        result = call(
            base + "hisAnnouncement/query",
            data={
                "pageNum": 1,
                "pageSize": 30,
                "column": column,
                "tabName": "fulltext",
                "stock": f"{code},{org}",
                "seDate": f"{start}~{end}",
                "isHLtitle": "false",
            },
        ).json()
        for item in result.get("announcements") or []:
            doc = str(item["announcementId"])
            title = re.sub("<[^>]+>", "", html.unescape(item["announcementTitle"]))
            stamp = datetime.fromtimestamp(int(item["announcementTime"]) / 1000, ZONE)
            attachment = item.get("adjunctUrl") or ""
            pdf_url = (
                "https://static.cninfo.com.cn/" + attachment
                if re.fullmatch(r"[\w/-]+\.pdf", attachment, re.IGNORECASE)
                else None
            )
            if ds == "文件":
                if not pdf_url:
                    continue
                yield {
                    "security_id": symbol,
                    "document_id": doc,
                    "content_hash": hashlib.sha256(pdf_url.encode()).hexdigest()[:32],
                    "as_of": stamp.date().isoformat(),
                    "title": title,
                    "category": item.get("announcementType") or "公告PDF",
                    "publisher": "巨潮资讯",
                    "url": pdf_url,
                    "parse_status": "indexed",
                }
            elif ds == "风险事件":
                matched = next((kw for kw in RISK_KEYWORDS if kw in title), None)
                if not matched:
                    continue
                yield {
                    "security_id": symbol,
                    "event_id": f"{symbol}/{doc}",
                    "category": matched,
                    "event_at": stamp.isoformat(),
                    "status": "disclosed",
                    "document_id": doc,
                }


def chinamoney(call, ds, market, symbols, start, end, cache):
    """中国外汇交易中心公开人民币外汇即期报价（参照 AKShare fx_spot_quote）。"""
    res = call(
        "https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/fx/rfx-sp-quot.json",
        headers={"User-Agent": "Mozilla/5.0"},
    ).json()
    now_iso = datetime.now(ZONE).isoformat()
    for row in res.get("records") or []:
        pair = str(row.get("ccyPair") or "")
        if "/" not in pair:
            continue
        base, quote = pair.split("/", 1)
        # 中间价缺失时仅使用双边报价的均值，避免把单边报价当作中间价。
        rate = row.get("midprice")
        missing = (None, "", "-", "--", "---")
        if rate in missing:
            bid, ask = row.get("bidPrc"), row.get("askPrc")
            if bid in missing or ask in missing:
                continue
            rate = str((Decimal(str(bid)) + Decimal(str(ask))) / 2)
        if Decimal(str(rate)) <= 0:
            continue
        yield {
            "base": base.strip(),
            "quote": quote.strip(),
            "fix_at": now_iso,
            "rate": rate,
        }

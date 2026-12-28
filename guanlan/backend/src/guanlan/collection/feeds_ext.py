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
            if page > 1:
                raise ValueError("incomplete")
            break
        # 仅取最新一期时允许主动截断。历史请求不能把未读取的后续页标为已完成。
        if max_pages > 1 and int(res.get("pages") or 1) > max_pages:
            raise ValueError("incomplete")
        yield from res["data"]
        if page >= int(res.get("pages") or 1):
            break
        page += 1


def _market_rows(call, host: str, fs: str, fields: str):
    """按代码稳定排序。上游可能缩小页容量，按实际行数核对总量，避免缺页或重复统计。"""
    total = None
    received = 0
    seen = set()
    for page in range(1, 1001):
        data = call(
            f"https://{host}/api/qt/clist/get",
            params={
                "pn": page, "pz": 500, "po": 1, "np": 1, "fltt": 2, "invt": 2,
                "fid": "f12", "fs": fs, "fields": fields,
            },
        ).json().get("data") or {}
        rows = data.get("diff") or []
        if not rows or ("f124" in fields and "total" not in data):
            raise ValueError("incomplete")
        if total is None:
            total = int(data.get("total", len(rows)))
        if int(data.get("total", total)) != total or received + len(rows) > total:
            raise ValueError("incomplete")
        for row in rows:
            code = row.get("f12")
            if code is not None:
                if code in seen:
                    raise ValueError("incomplete")
                seen.add(code)
            yield row
        received += len(rows)
        if received == total:
            return
    raise ValueError("incomplete")


def _market_summary(call, market: str, end) -> dict:
    """核对当日全量行情。未报价不能推定停牌，部分金额不能当作全市场成交额。"""
    total = up = down = flat = unknown = amounts = 0
    subtotal = Decimal(0)
    empty = (None, "", "-", "--")
    for row in _market_rows(call, "push2.eastmoney.com", MARKET_LIST_FS[market], "f2,f3,f6,f12,f124"):
        code = str(row.get("f12", ""))
        if (not re.fullmatch(r"[0-9]{5}" if market == "HK" else r"[0-9]{6}", code)
                or _market_prefix(code, "") != market):
            raise ValueError("identity")
        total += 1
        stamp = row.get("f124")
        if stamp in empty or datetime.fromtimestamp(int(stamp), ZONE).date() != end:
            unknown += 1
            continue
        price, pct, amount = row.get("f2"), row.get("f3"), row.get("f6")
        if price in empty or pct in empty:
            unknown += 1
        else:
            value, change = Decimal(str(price)), Decimal(str(pct))
            if not value.is_finite() or value <= 0 or not change.is_finite():
                raise ValueError("invalid_bar")
            up += change > 0
            down += change < 0
            flat += change == 0
        if amount not in empty:
            money = Decimal(str(amount))
            if not money.is_finite() or money < 0:
                raise ValueError("invalid_bar")
            subtotal += money
            amounts += 1
    if unknown == total:
        raise ValueError("no_data")
    return {
        "universe_id": f"{market}_ALL", "trade_date": str(end),
        "total": total, "up": up, "down": down, "flat": flat, "unknown": unknown,
        "amount": str(subtotal) if amounts == total else None,
        "amount_count": amounts, "known_amount": str(subtotal) if amounts else None,
        "method": "eastmoney_clist_snapshot",
    }


def eastmoney_ext(call, ds, market, symbols, start, end, cache):
    """东方财富扩展公开数据集适配器。"""
    now_iso = datetime.now(ZONE).isoformat()
    dc_web = "https://datacenter-web.eastmoney.com/api/data/v1/get"
    dc_sec = "https://datacenter.eastmoney.com/securities/api/data/v1/get"

    if ds in ("热门题材榜", "题材龙头"):
        # 沪深京共用一份概念板块行情，按上游行情日期过滤休市日的过期快照。
        rows = _market_rows(
            call,
            "17.push2.eastmoney.com",
            "m:90+t:3+f:!50",
            "f12,f14,f3,f104,f105,f128,f136,f124",
        )
        ranked = sorted(
            (
                r
                for r in rows
                if _ratio(r.get("f3")) is not None
                and datetime.fromtimestamp(int(r["f124"]), ZONE).date() == end
            ),
            key=lambda r: (-Decimal(str(r["f3"])), r["f12"]),
        )
        for rank, row in enumerate(ranked, 1):
            fact = {
                "theme_id": row["f12"],
                "theme_name": row["f14"],
                "trade_date": str(end),
                "heat_rank": rank,
                "change_ratio": _ratio(row["f3"]),
            }
            if ds == "热门题材榜":
                yield dict(fact, rising=row.get("f104"), falling=row.get("f105"))
            elif row.get("f128") not in (None, "", "-", "--"):
                yield dict(
                    fact, leader=row["f128"], leader_change=_ratio(row.get("f136"))
                )
        return
    if ds == "板块目录":
        for group_type, fs in (("industry", "m:90+t:2+f:!50"), ("concept", "m:90+t:3+f:!50")):
            for row in _market_rows(call, "17.push2.eastmoney.com", fs, "f12,f14"):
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
        for row in _market_rows(call, "33.push2.eastmoney.com", fs, "f12,f14"):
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
            if not result.get("klines"):
                raise ValueError("incomplete")
            if f"{result.get('market')}.{result.get('code')}" != secid:
                raise ValueError("identity")
            dates = set()
            for line in result["klines"]:
                p = line.split(",")
                stamp = _day(p[0])
                if len(p) < 5 or any(v in ("", "-", "--") for v in p[1:5]):
                    raise ValueError("invalid_bar")
                if not str(start) <= stamp <= str(end):
                    continue
                if stamp in dates:
                    raise ValueError("invalid_bar")
                dates.add(stamp)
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
            if not dates:
                raise ValueError("incomplete")

        return

    if ds == "市场汇总":
        yield _market_summary(call, market, end)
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
                    "filter": f"({date_col}>='{start}')({date_col}<='{end}')",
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
            # 手动更新仅取最新一期，定时补采按历史水位限制返回区间。
            latest = cache.get("latest_only", False)
            cutoff = f"(END_DATE<='{end}')" if latest else ""
            if cache.get("period_window"):
                cutoff = f"(END_DATE>='{start}')(END_DATE<='{end}')"
            for row in _em_pages(
                call,
                dc_sec,
                {
                    "reportName": "RPT_F10_EH_EQUITY",
                    "columns": "SECUCODE,SECURITY_CODE,END_DATE,TOTAL_SHARES,UNLIMITED_SHARES,FREE_SHARES,CHANGE_REASON",
                    "filter": f'(SECUCODE="{secucode}")' + cutoff,
                    "pageSize": 1 if latest else 500,
                    "sortColumns": "END_DATE",
                    "sortTypes": "-1",
                    "source": "HSF10",
                    "client": "PC",
                },
                max_pages=1 if latest else 5,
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
            # 手动更新仅取最新一期，定时补采按历史水位限制返回区间。
            latest = cache.get("latest_only", False)
            cutoff = f"(REPORT_DATE<='{end}')" if latest else ""
            if cache.get("period_window"):
                cutoff = f"(REPORT_DATE>='{start}')(REPORT_DATE<='{end}')"
            res = call(
                "https://datacenter.eastmoney.com/securities/api/data/get",
                params={
                    "type": "RPT_F10_FINANCE_MAINFINADATA",
                    "sty": "APP_F10_MAINFINADATA",
                    "filter": f'(SECUCODE="{secucode}")' + cutoff,
                    "p": 1,
                    "ps": 1 if latest else 200,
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
                    "filing_date": row.get("NOTICE_DATE"),
                    "basis": str(row.get("REPORT_TYPE") or "报告期"),
                    # 金额为元，同比为百分数，扩展字段随指标记录一并保存。
                    "parent_profit": row.get("PARENTNETPROFIT"),
                    "adjusted_profit": row.get("KCFJCXSYJLR"),
                    "adjusted_profit_yoy": _ratio(row.get("KCFJCXSYJLRTZ")),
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
                        "filing_date": row.get("NOTICE_DATE"),
                        "source_updated_at": row.get("UPDATE_DATE"),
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

        if ds == "股东机构":
            for row in _em_pages(
                call,
                dc_sec,
                {
                    "reportName": "RPT_F10_EH_HOLDERS",
                    "columns": "ALL",
                    "filter": f'(SECUCODE="{secucode}")(END_DATE>=\'{start}\')(END_DATE<=\'{end}\')',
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
                    "filing_date": row.get("NOTICE_DATE"),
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
                if str(row.get("stockCode") or code) != code or not row.get("publishDate"):
                    continue
                pdate = _day(row["publishDate"])
                fy = int(str(row.get("predictThisYear") or pdate[:4])[:4])
                yield {
                    "security_id": symbol,
                    "report_id": info_code or f"{symbol}/{pdate}/{row.get('title','')[:24]}",
                    "title": row.get("title"),
                    "published_at": row["publishDate"],
                    "fiscal_year": fy,
                    "as_of": pdate,
                    "institution": row.get("orgSName"),
                    "analyst": row.get("researcher"),
                    "rating": row.get("emRatingName"),
                    "eps": row.get("predictThisYearEps"),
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
                    "filing_date": row.get("NOTICE_DATE"),
                    "shares": row.get("PF_NUM"),
                    "ratio": _ratio(row.get("PF_HOLD_RATIO")),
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
            if item.get("secCode", code) != code or item.get("orgId", org) != org:
                raise ValueError("identity")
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

"""东方财富港股 F10。报告期只用于报表关联，不能推断历史公开时间。"""

from datetime import date

URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
REPORTS = {"资产负债表": "BALANCE", "利润表": "INCOME", "现金流量表": "CASHFLOW"}


def fetch_rows(call, report, columns, where, sort):
    """按上游声明页数读取，兼容不含 pages 的单页目录。"""
    page = 1
    while True:
        data = call(
            URL,
            params={
                "reportName": report,
                "columns": columns,
                "filter": where,
                "sortColumns": sort,
                "sortTypes": "-1" if "," not in sort else "-1,1",
                "source": "F10",
                "client": "PC",
                "pageNumber": page,
                "pageSize": 500,
            },
        ).json()["result"]
        yield from data["data"]
        if page >= int(data.get("pages", 1)):
            break
        page += 1


def collect(call, ds, symbol, start, end, cache):
    """按财年、币种与准则保留目录和原始科目，遇到报告期歧义整批拒绝。"""
    code = symbol.split(".")[1]
    if ds == "公司行动":
        for r in fetch_rows(
            call,
            "RPT_HKF10_MAIN_DIVBASIC",
            "SECURITY_CODE,UPDATE_DATE,REPORT_TYPE,EX_DIVIDEND_DATE,DIVIDEND_DATE,TRANSFER_END_DATE,YEAR,PLAN_EXPLAIN,IS_BFP",
            f'(SECURITY_CODE="{code}")(IS_BFP="0")',
            "NOTICE_DATE,EX_DIVIDEND_DATE",
        ):
            if r["SECURITY_CODE"] != code:
                raise ValueError("identity")
            stamp = r.get("EX_DIVIDEND_DATE") or r["UPDATE_DATE"]
            yield {
                "security_id": symbol,
                "event_id": f"{symbol}/{r['YEAR']}/{r['REPORT_TYPE']}/{stamp}",
                "as_of": stamp,
                "action_type": "分红",
                "ex_date": r.get("EX_DIVIDEND_DATE"),
                "pay_date": r.get("DIVIDEND_DATE"),
                "plan": r.get("PLAN_EXPLAIN"),
                "updated": r.get("UPDATE_DATE"),
            }
        return
    where = f'(SECUCODE="{code}.HK")'
    # 单股不同报表的增量区间可能不同，不能沿用另一窗口过滤后的报告期。
    window = (symbol, start, end)
    if window not in cache:
        headers = {}
        for packet in fetch_rows(
            call,
            "RPT_CUSTOM_HKSK_APPFN_CASHFLOW_SUMMARY",
            "SECUCODE,SECURITY_CODE,SECURITY_NAME_ABBR,START_DATE,REPORT_DATE,FISCAL_YEAR,CURRENCY,ACCOUNT_STANDARD,REPORT_TYPE",
            where,
            "REPORT_DATE",
        ):
            for r in packet["REPORT_LIST"]:
                period = date.fromisoformat(r["REPORT_DATE"][:10])
                if not start <= period <= end:
                    continue
                if period in headers or r.get("SECURITY_CODE", code) != code:
                    raise ValueError("identity")
                # FISCAL_YEAR 也可能是财年结束月日，例如 12-31，不能直接写整数列。
                fiscal = str(r.get("FISCAL_YEAR") or "")
                headers[period] = {
                    "security_id": symbol,
                    "report_id": f"{symbol}/{period}",
                    "report_period": str(period),
                    "start_date": r.get("START_DATE"),
                    "period": r.get("REPORT_TYPE"),
                    "currency": r.get("CURRENCY"),
                    "standard": r.get("ACCOUNT_STANDARD"),
                    "fiscal_year": int(fiscal)
                    if len(fiscal) == 4 and fiscal.isdecimal()
                    else None,
                    "fiscal_year_raw": fiscal,
                }
        cache[window] = headers
    headers = cache[window]
    if ds == "财报头":
        yield from headers.values()
        return
    if not headers:
        return
    dates = ",".join(f"'{d}'" for d in headers)
    for name in REPORTS if ds == "财报原项" else [ds]:
        groups = {}
        key = (window, name)
        if key not in cache:
            for r in fetch_rows(
                call,
                f"RPT_HKF10_FN_{REPORTS[name]}_PC",
                "SECUCODE,SECURITY_CODE,REPORT_DATE,STD_ITEM_CODE,STD_ITEM_NAME,AMOUNT",
                where + f"(REPORT_DATE in ({dates}))",
                "REPORT_DATE,STD_ITEM_CODE",
            ):
                period = date.fromisoformat(r["REPORT_DATE"][:10])
                if r["SECURITY_CODE"] != code or period not in headers:
                    raise ValueError("identity")
                line = {
                    "item_code": r["STD_ITEM_CODE"],
                    "item_name": r["STD_ITEM_NAME"],
                    "raw_value": r["AMOUNT"],
                }
                groups.setdefault(period, []).append(line)
            cache[key] = groups
        for period, items in cache[key].items():
            if ds == "财报原项":
                for item in items:
                    yield {**headers[period], "statement": name, **item}
            else:
                yield {**headers[period], "raw_items": items, **accounts(ds, items)}


# 仅映射含义明确的同表科目，保留源数据，避免将归母利润当成合并净利润。
ALIASES = {
    "利润表": {
        "收入": "revenue",
        "营业额": "revenue",
        "营业收入": "revenue",
        "收益": "revenue",
        "经营溢利": "operating_profit",
        "除税前溢利": "pretax",
        "除税后溢利": "net_income",
        "毛利": "gross_profit",
        "年内溢利": "net_income",
        "期内溢利": "net_income",
        "股东应占溢利": "parent_profit",
        "本公司拥有人应占溢利": "parent_profit",
    },
    "资产负债表": {
        "资产总值": "assets",
        "总资产": "assets",
        "资产总额": "assets",
        "总负债": "liabilities",
        "负债总额": "liabilities",
        "负债总值": "liabilities",
        "流动资产合计": "current_assets",
        "流动负债合计": "current_liabilities",
        "流动资产总值": "current_assets",
        "流动负债总值": "current_liabilities",
        "商誉": "goodwill",
        "保留盈利": "retained_earnings",
        "保留溢利(累计亏损)": "retained_earnings",
        "少数股东权益": "minority",
        "权益总额": "equity",
        "总权益": "equity",
        "现金及现金等价物": "cash",
    },
    "现金流量表": {
        "经营活动所得现金净额": "operating",
        "经营业务现金净额": "operating",
        "投资业务现金净额": "investing",
        "融资业务现金净额": "financing",
        "经营活动产生的现金流量净额": "operating",
        "投资活动产生的现金流量净额": "investing",
        "融资活动产生的现金流量净额": "financing",
        "筹资活动产生的现金流量净额": "financing",
    },
}


def accounts(dataset: str, items: list) -> dict:
    """只提升唯一数值，陌生科目、重复冲突和非数值保留在原项中。"""
    from decimal import Decimal, InvalidOperation

    values = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        key = ALIASES.get(dataset, {}).get(item.get("item_name"))
        if key:
            try:
                value = Decimal(str(item.get("raw_value")))
            except InvalidOperation:
                continue
            if value.is_finite():
                values.setdefault(key, set()).add(value)
    return {k: str(next(iter(v))) for k, v in values.items() if len(v) == 1}

"""质量扫描的字段口径。按证券批次读取，不为缺失的量化输入填零。"""

from collections import defaultdict

from ..market.inputs import (
    BASE_SQL,
    FINANCIAL,
    VALUATIONS,
    financial_rows,
    financial_updates,
    trading_state,
)

DAILY = (
    "日线",
    "开盘",
    "最高",
    "最低",
    "收盘",
    "成交量",
    "成交额",
    "换手率",
    "价格关系",
    "可比价依据",
    "VWAP输入",
)
FIN_LABELS = ("ROE", "ROA", "毛利率", "净利率", "利润同比", "营收同比")
FIELDS = {
    "估值": ("PE", "PB", "PS", "总市值", "流通市值", "股息率"),
    "技术指标": ("MA20", "MACD"),
    "复权因子": ("复权因子",),
    "资金分档": ("主力净额", "主力占比", "资金五档", "主力分档一致性"),
}
COLUMNS = {
    "日线": ("opening", "high", "low", "closing", "volume", "amount", "turnover"),
    "估值": tuple(VALUATIONS),
    "技术指标": ("ma20", "macd"),
    "复权因子": ("factor",),
}


def checks(ds: str) -> str:
    """生成白名单聚合表达式。主力两项必须来自主力记录，五档只计算明确的非空净额。"""
    if ds == "资金分档":
        return """bool_or(bucket='主力' AND net IS NOT NULL) AS f0,
        bool_or(bucket='主力' AND net_ratio IS NOT NULL) AS f1,
        count(DISTINCT bucket) FILTER (WHERE net IS NOT NULL AND
        bucket IN ('主力','小单','中单','大单','超大单'))=5 AS f2,
        CASE WHEN count(*) FILTER(WHERE bucket IN ('主力','大单','超大单') AND net IS NOT NULL)=3
          AND count(DISTINCT bucket) FILTER(WHERE bucket IN ('主力','大单','超大单') AND net IS NOT NULL)=3
          AND count(DISTINCT provider) FILTER(WHERE bucket IN ('主力','大单','超大单'))=1
          AND count(DISTINCT coalesce(rule,'')) FILTER(WHERE bucket IN ('主力','大单','超大单'))=1
        THEN abs(sum(CASE WHEN bucket='主力' THEN net ELSE -net END)
          FILTER(WHERE bucket IN ('主力','大单','超大单')))<=1 END AS f3"""
    if ds == "复权因子":
        return "bool_or(factor>0) AS f0"
    values = []
    for col in COLUMNS[ds]:
        condition = f'isfinite("{col}"::double)'
        if col in ("opening", "high", "low", "closing", "market_cap", "float_cap"):
            condition += f' AND "{col}"::double>0'
        if col in ("volume", "amount", "turnover"):
            condition += f' AND "{col}"::double>=0'
        values.append(condition)
    if ds == "日线":
        values.extend(
            [
                """low::double>0 AND low::double<=opening::double AND low::double<=closing::double
               AND high::double>=opening::double AND high::double>=closing::double""",
                f"isfinite({BASE_SQL}) AND ({BASE_SQL})>0",
                "volume::double>0 AND amount::double>0 AND isfinite(amount::double/NULLIF(volume::double,0))",
            ]
        )
    return ",".join(
        f"bool_or({condition}) AS f{i}" for i, condition in enumerate(values)
    )


def statuses(db, codes, lo, hi):
    """交易状态既决定停牌排除，也决定回测能否判断风险资格。"""
    return {
        (r["symbol"], r["business_date"]): trading_state(r)
        for r in db.facts(
            "security_status",
            """SELECT symbol,business_date,suspended,risk_tag,extra->>'quote_name' AS quote
           FROM security_status WHERE symbol=ANY(?) AND business_date BETWEEN ? AND ?""",
            (codes, lo, hi),
            symbols=codes,
            lo=lo,
            hi=hi,
        )
    }


def reports(db, codes, hi):
    """按披露日排列六个指标的有效性，窗口开始前的有效报告可继续沿用。"""
    result = defaultdict(list)
    if codes:
        rows = financial_rows(db, codes, hi)
        for released, row in financial_updates(rows):
            result[row["symbol"]].append(
                (
                    released,
                    row["report_period"],
                    tuple(row[k] is not None for k in FINANCIAL),
                )
            )
    return result

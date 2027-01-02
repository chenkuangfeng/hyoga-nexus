"""量化与本地质量检查共用的输入语义，不依赖模型框架或调度器。"""

import re
from datetime import date
from itertools import groupby
from operator import itemgetter

# 仅在非复权日线上使用。缺失、非有限或非正的参考价不能阻止下一种回退。
BASE_SQL = """coalesce(
    CASE WHEN isfinite(reference_price::double) AND reference_price::double>0 THEN reference_price::double END,
    CASE WHEN isfinite(previous_close::double) AND previous_close::double>0 THEN previous_close::double END,
    CASE WHEN isfinite(change_pct::double) AND change_pct::double > -1
        THEN closing::double/nullif(1+change_pct::double,0) END)"""


def trading_state(row: dict) -> int:
    """停牌为 -1，风险证券为 -2，明确正常为 1，缺判断依据为 0。"""
    if row["suspended"]:
        return -1
    if row["suspended"] is None:
        return 0
    tag = (row["risk_tag"] or "").strip().upper()
    quote = (row["quote"] or "").strip().upper()
    if tag in ("1", "ST", "*ST", "SST", "S*ST") or re.match(r"^S?[*]?ST", quote):
        return -2
    return int(tag in ("0", "NORMAL", "正常") or bool(quote))


VALUATIONS = {
    "pe": "市盈率",
    "pb": "市净率",
    "ps": "市销率",
    "market_cap": "总市值（元）",
    "float_cap": "流通市值（元）",
    "dividend_yield": "股息率",
}
FINANCIAL = {
    "roe": "净资产收益率",
    "roa": "总资产收益率",
    "gross_margin": "毛利率",
    "net_margin": "净利率",
    "profit_yoy": "净利润同比",
    "revenue_yoy": "营收同比",
}
FLOW = {"net": "主力净流入（元）", "net_ratio": "主力净流入占比"}


def visibility(extra):
    """披露日没有时分时，从下一交易日开始可用；缺日期不猜测。"""
    values = []
    for key in (
        "published_at",
        "filing_date",
        "disclosure_date",
        "announce_date",
        "ann_date",
    ):
        if value := extra.get(key):
            try:
                values.append(date.fromisoformat(str(value)[:10]))
            except ValueError:
                return None
    return max(values, default=None)


def financial_updates(records):
    """按披露时间产生可见报告。晚披露的旧报告不覆盖已披露的新报告，同期修订按输入顺序生效。"""
    # 上游按证券、报告期、写入顺序排列，逐股排序避免将全市场财报展开至内存。
    for _, group in groupby(records, key=itemgetter("symbol")):
        updates = []
        for row in group:
            released = visibility(row["extra"] or {})
            if released and row["report_period"] and released >= row["report_period"]:
                updates.append((released, row))
        latest = date.min
        for released, row in sorted(updates, key=itemgetter(0)):
            if row["report_period"] >= latest:
                latest = row["report_period"]
                yield released, row

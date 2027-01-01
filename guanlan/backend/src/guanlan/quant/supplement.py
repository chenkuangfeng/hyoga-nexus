"""按请求读取非行情特征，避免日线策略加载完整财务库。"""

from datetime import date

import numpy as np
import pandas as pd

from ..selection.store import Gap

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
EXTRA = {
    f"{prefix}.{key}": {"group": label, "formula": name}
    for prefix, label, source in (
        ("VAL", "估值与规模", VALUATIONS),
        ("FIN", "质量与成长", FINANCIAL),
        ("FLOW", "资金", FLOW),
    )
    for key, name in source.items()
}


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


def supplement(db, inputs, keys, *, preview=False):
    """缺失特征保留空值。财务按已披露的最新报告期向后填充。"""
    from .library import prepare, requirements

    keys = {k for k in keys if k}
    deps = set().union(*(requirements(k) for k in keys))
    load_extra(db, inputs, keys | deps, preview=preview)
    prepare(db, inputs, keys)


def load_extra(db, inputs, keys, *, preview=False):
    """按业务日期与披露时间展开基础列。"""
    f, _, eligible = inputs
    days = eligible.index
    wanted = EXTRA.keys() & set(keys) - f.keys()
    if not wanted:
        return
    if len(wanted) * eligible.size > 100_000_000:
        raise Gap("附加因子超出内存预算，请缩短历史")
    for key in wanted:
        f[key] = pd.DataFrame(np.nan, index=days, columns=eligible.columns)
    for prefix in ("FIN", "VAL", "FLOW"):
        names = {k.split(".")[1]: k for k in wanted if k.startswith(prefix + ".")}
        if not names:
            continue
        if prefix == "FIN":
            records = db.execute(
                "SELECT * FROM financial_indicator WHERE report_period<=%s ORDER BY report_period,updated_at,id",
                (days[-1],),
            )
        elif prefix == "VAL":
            records = db.stream_facts(
                "valuation_daily",
                "SELECT * FROM valuation_daily WHERE business_date BETWEEN ? AND ? ORDER BY business_date,basis",
                [days[0], days[-1]],
                lo=days[0],
                hi=days[-1],
            )
        else:
            records = db.execute(
                "SELECT * FROM capital_flow WHERE bucket='主力' AND business_date BETWEEN %s AND %s ORDER BY updated_at,id",
                (days[0], days[-1]),
            )
        for row in records:
            s = row["symbol"]
            if s not in eligible:
                continue
            if prefix == "FIN":
                released = visibility(row["extra"] or {})
                if not released or released < row["report_period"]:
                    continue
                start = days.searchsorted(released, side="right")
                if start == len(days):
                    continue
                for name, key in names.items():
                    f[key].loc[days[start] :, s] = (
                        float(row[name]) if row[name] is not None else np.nan
                    )
            elif row["business_date"] in days:
                for name, key in names.items():
                    if row[name] is not None:
                        f[key].at[row["business_date"], s] = float(row[name])
    for key in wanted:
        if not preview and not f[key].notna().any().any():
            raise Gap(f"{key} 缺少同期数据或有效披露日期")


def members(db, pool, subjects, concept=False):
    """同类成分取并集，不同维度取交集。观测之前不回填成分。"""
    table = (
        "public_ths_concept_members"
        if concept
        else "public_index_stock_cons_weight_csindex"
    )
    rows = db.execute(
        f"""SELECT subject,business_date,array_agg(lpad(record_id,6,'0')) codes FROM {table}
    WHERE (%s OR provider='ths') AND subject=ANY(%s) AND business_date<=%s AND record_id ~ '^[0-9]{1,6}$' GROUP BY 1,2 ORDER BY business_date DESC""",
        (not concept, subjects, pool.index[-1]),
    ).fetchall()
    if not rows:
        raise Gap("未找到相应成分历史，请检查名称和数据覆盖")
    current = {}
    for d in pool.index:
        while rows and rows[-1]["business_date"] <= d:
            r = rows.pop()
            current[r["subject"]] = set(r["codes"])
        codes = set().union(*current.values())
        pool.loc[d] &= [s[3:] in codes for s in pool.columns]

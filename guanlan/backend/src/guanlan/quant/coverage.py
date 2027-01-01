"""数据集预览的输入来源与填充前覆盖，沿用诊断窗口和入池规则。"""

import ast

import numpy as np

from .custom import expression
from .library import requirements
from .supplement import EXTRA

DAILY = {
    "bars": "基础行情（以收盘价检查）",
    "open": "开盘",
    "high": "最高",
    "low": "最低",
    "close": "收盘",
    "volume": "成交量",
    "vwap": "成交均价",
    "amount": "成交额",
}
SOURCES = {
    "VAL": ("每日估值", "valuation_daily", "股票与交易日相同"),
    "FIN": (
        "财务指标",
        "financial_indicator",
        "披露后首个交易日起沿用至下一份有效报告",
    ),
    "FLOW": ("资金流向", "capital_flow", "同股同日的主力资金"),
    "sector": ("行业成分", "public_ths_industry_members", "截至当日最近的行业快照"),
    "limit": ("交易状态", "security_status", "同股同日涨停判断"),
    "index": ("指数行情", "index_daily_bar", "沪深300同日开盘与收盘"),
    "daily": ("日线行情", "daily_bar", "同股同日的可用行情"),
}


def describe(key):
    """从白名单输入生成来源、显示名与对齐口径。"""
    group = "daily" if key in DAILY else key.split(".")[0]
    source, table, rule = SOURCES[group]
    label = EXTRA[key]["formula"] if key in EXTRA else DAILY.get(key, source)
    return {"key": key, "source": source, "table": table, "rule": rule, "label": label}


def dependencies(spec):
    """列出共享行情基准、自定义公式字段、额外加载列和中性化输入。"""
    users = {"bars": ["基础面板"]}
    for key in spec.features:
        need = requirements(key)
        if key in EXTRA:
            need.add(key)
        elif key.startswith("X."):
            need.update(
                n.id
                for n in ast.walk(expression(key))
                if isinstance(n, ast.Name) and n.id in DAILY
            )
        elif not need.intersection(EXTRA) or key in ("FLOW.DIV", "GTJA.030", "alpha56"):
            need.add("bars")
        for field in sorted(need - {"market"}):
            users.setdefault(field, []).append(key)
    for mode, key in [("行业中性", "sector"), ("市值中性", "VAL.market_cap")]:
        if spec.transform == mode:
            users.setdefault(key, []).append(mode)
    return [dict(**describe(k), users=v) for k, v in users.items()]


def measure(spec, fields, pool, db):
    """仅保留入池的有效计数和末三条匹配，避免持久化全市场面板。"""
    mask = pool.to_numpy(dtype=bool)
    last = np.argwhere(mask)[-3:]
    result = {}
    for row in dependencies(spec):
        key = row["key"]
        if key == "bars":
            frame = fields["close"]
        elif key == "sector" and key not in fields:
            from .ranking import industries

            groups = industries(db, pool.index)
            frame = pool.copy().astype(object)
            for day in pool.index:
                frame.loc[day] = [groups[day].get(s[3:]) for s in pool.columns]
        elif key == "index":
            frame = fields["banchmarkindexclose"].where(
                fields["banchmarkindexopen"].notna()
            )
        elif key in fields:
            frame = fields[key]
        else:
            continue
        frame = frame.loc[pool.index]
        good = (
            frame.notna().to_numpy()
            if key == "sector"
            else np.isfinite(frame.to_numpy())
        )
        result[key] = {
            "valid": int((good & mask).sum()),
            "samples": [
                {
                    "date": str(pool.index[i]),
                    "symbol": str(pool.columns[j]),
                    "value": str(frame.iat[i, j]) if good[i, j] else None,
                }
                for i, j in last
            ],
        }
    return result

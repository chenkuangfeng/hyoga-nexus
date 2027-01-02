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


def acquisition(db, data):
    """从实际依赖生成采集清单。来源凭据、实收边界和训练可用性分别判断。"""
    from datetime import datetime

    from ..collection import plans
    from ..collection.source_audit import report
    from ..collection.tables import DATASET_TABLES, SCHEMA
    from ..market.windows import ZONE, cutoff, start_date
    from ..selection.store import Gap, calendar

    required = {
        "日历": {"is_open", "calendar_date"},
        "证券": {"list_date", "delist_date", "name"},
        "交易状态": {"suspended", "risk_tag"},
        "日线": {
            "open",
            "high",
            "low",
            "close",
            "amount",
            "volume",
            "previous_close",
            "change_pct",
            "reference_price",
        },
    }
    pool = data.pool

    def members(scope):
        if scope in ("industry", "concept"):
            required[
                "同花顺" + ("行业" if scope == "industry" else "概念") + "成员"
            ] = {"trade_date", "subject", "record_id"}
        elif scope == "dragon":
            required["龙虎榜"] = {"trade_date", "security_id"}
        elif scope == "index":
            required["指数成分权重"] = {"trade_date", "subject", "record_id"}

    members(pool.scope)
    if data.learning.target == "industry_excess":
        members("industry")
    names = {t: d for d, t in DATASET_TABLES.items()}
    for row in dependencies(data.learning):
        field = row["key"]
        if field == "sector":
            members("industry")
        elif field == "index":
            required["指数"] = {"index_id", "open", "close"}
        elif field == "limit":
            required["交易状态"].add("limit_up")
        elif field in EXTRA:
            required.setdefault(names[row["table"]], set()).add(field.split(".")[1])
    if "指标" in required:
        required["指标"].update(["report_period", "published_at"])
    end = data.end or cutoff(datetime.now(ZONE))
    start = error = None
    try:
        start = calendar(db, end, data.rules.include_bj, data.days)[0]
    except Gap as exc:
        error = str(exc)
    # 只读计划，不推断供应商授权或扩大自选范围。
    choices = {ds: [] for ds in required}
    today = cutoff(datetime.now(ZONE))
    for task in db.execute(
        "SELECT code,schedule_config->'collection' AS cfg FROM schedule_task"
    ):
        owner = task["code"]
        cfg = task["cfg"] or {}
        if owner not in plans.DEFAULT:
            continue
        for ds in required.keys() & set(cfg.get("datasets", [])):
            rule = cfg.get("rules", {}).get(ds, {})
            years = rule.get("years") or cfg.get("years")
            choices[ds].append(
                {
                    "plan": plans.NAMES[plans.category(owner, ds)],
                    "source": rule.get("source") or cfg.get("source"),
                    "markets": cfg.get("exchanges") or cfg.get("markets") or [],
                    "since": start_date(today, years) if years else None,
                }
            )
    receipts = {
        (r["dataset"], r["market"], r["provider"]): r
        for r in db.execute("""
        SELECT DISTINCT ON(dataset,market,provider) dataset,market,provider,first_day,last_day,fields,records,observed_at
        FROM input_receipt ORDER BY dataset,market,provider,id DESC""")
    }
    rows = []
    for route in report(db):
        ds, market, provider = (route[k] for k in ("dataset", "market", "provider"))
        if (
            ds not in required
            or market == "HK"
            or (market == "BJ" and not data.rules.include_bj)
        ):
            continue
        if ds == "指数" and market != "SH":
            continue
        state = route["configuration"]
        if (
            provider == "tushare_pro"
            and ds == "资金分档"
            and "net_ratio" in required[ds]
        ):
            state = "不提供主力占比"
        last = receipts.get((ds, market, provider))
        observed = set(last["fields"]) if last else set()
        if observed.intersection(
            {"filing_date", "disclosure_date", "announce_date", "ann_date"}
        ):
            observed.add("published_at")
        selections = [
            c for c in choices[ds] if not c["markets"] or market in c["markets"]
        ]
        rows.append(
            {
                "plans": sorted({c["plan"] + " · " + c["source"] for c in selections}),
                "short": bool(
                    start
                    and selections
                    and all(c["since"] and start < c["since"] for c in selections)
                ),
                "dataset": ds,
                "market": market,
                "provider": provider,
                "state": state,
                "last": last,
                "absent": sorted(required[ds] - observed) if last else [],
                "units": {
                    k: SCHEMA[ds]["fields"].get(k, ["", "日期"])[1]
                    for k in sorted(required[ds])
                },
            }
        )
    return {
        "start": start,
        "end": end,
        "days": data.days,
        "error": error,
        "rows": rows,
        "warning": "自选样本存在选择偏差" if pool.scope == "watch" else None,
    }

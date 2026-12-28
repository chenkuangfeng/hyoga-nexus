"""年度财务体检。仅使用已过滤的披露记录；缺项不补零，跨年只比较相同口径。"""

import math
import re
from datetime import date
from statistics import median

from ..collection.feeds import ACCOUNTS
from ..watchlist import _latest_dataset_rows
from .fundamentals import CURRENCIES, _visible

FIELDS = {
    "资产负债表": (
        "assets",
        "liabilities",
        "equity",
        "goodwill",
        "current_assets",
        "current_liabilities",
        "retained_earnings",
        "long_term_debt",
        "net_debt",
        "minority",
        "cash",
    ),
    "利润表": ("net_income", "revenue", "gross_profit", "cost", "ebit"),
    "现金流量表": ("operating", "capex", "fcff", "equity_issued"),
}
MULTIPLES = ("pe", "pb", "ps", "forward_pe", "peg", "ev_ebitda")


def number(value) -> float | None:
    """拒绝缺失标记、非有限数及非金额字符串。"""
    try:
        result = float(str(value).replace(",", ""))
        return result if math.isfinite(result) and abs(result) < 1e30 else None
    except (ValueError, OverflowError):
        return None


def _annual(body: dict, day: date, hk: bool) -> bool:
    kind = " ".join(str(body.get(k) or "") for k in ("period", "report_type", "basis"))
    if re.search(
        r"中报|半年|中期|季报|季度|单季|interim|quarter|half.year|Q[1-4]", kind, re.IGNORECASE
    ):
        return False
    return bool(
        re.search(r"年报|年度|全年|annual|full.year|\bFY\b", kind, re.IGNORECASE)
        or body.get("fiscal_year_raw") == str(day)[5:]
        or (not hk and (day.month, day.day) == (12, 31))
    )


def annuals(reports: dict, hk: bool) -> list[dict]:
    """按来源、报告 ID、币种、准则、合并范围归组，保留最新可比的连续三期。"""
    groups = {}
    for name, keys in FIELDS.items():
        for row in reports.get(name, []):
            body = row["body"]
            day = row["business_date"]
            if not _annual(body, day, hk):
                continue
            currency = str(body.get("currency") or "").strip().upper()
            currency = CURRENCIES.get(currency, currency)
            standard = str(body.get("standard") or "").strip().upper()
            key = (
                day,
                row["provider"],
                body.get("report_id"),
                currency,
                standard,
                body.get("scope"),
            )
            group = groups.setdefault(
                key,
                {
                    "day": day,
                    "provider": row["provider"],
                    "currency": currency,
                    "standard": standard,
                    "scope": body.get("scope"),
                    "report_id": body.get("report_id"),
                    "sources": {},
                    "values": {},
                },
            )
            if name in group["sources"]:
                continue
            group["sources"][name] = {
                "id": row["id"],
                "filing_date": body.get("filing_date")
                or body.get("published_at")
                or body.get("notice_date"),
                "fetched_at": row["fetched_at"],
            }
            # 新浪旧记录只在原项中保存部分科目，按相同的科目映射补读。
            raw = {
                ACCOUNTS.get(pair[0]): pair[1]
                for pair in body.get("raw_items") or []
                if isinstance(pair, list)
                and len(pair) == 2
                and isinstance(pair[0], str)
            }
            for k in keys:
                value = number(body.get(k, raw.get(k)))
                if value is not None:
                    group["values"][k] = value
    if not groups:
        return []
    ordered = sorted(
        groups.values(),
        key=lambda r: (r["day"], len(r["sources"]), len(r["values"])),
        reverse=True,
    )
    current = ordered[0]
    years = [current]
    if not current["currency"] or not current["standard"]:
        return years
    for candidate in ordered[1:]:
        if (
            all(
                candidate[k] == current[k]
                for k in ("provider", "currency", "standard", "scope")
            )
            and 358 <= (years[-1]["day"] - candidate["day"]).days <= 372
        ):
            years.append(candidate)
            if len(years) == 3:
                break
    return years


def _ratio(x, y):
    return x / y if x is not None and y is not None and y > 0 else None


def _avg(a, b):
    return (a + b) / 2 if a is not None and b is not None else None


def _greater(a, b):
    return a > b if a is not None and b is not None else None


def health(years: list[dict], market_cap: float | None, manufacturing: bool) -> dict:
    """三因素杜邦、上市制造业原始 Z 与九项 F。市值必须已核对币种。"""
    c, p, old = ([r["values"] for r in years] + [{}, {}, {}])[:3]
    assets = _avg(c.get("assets"), p.get("assets"))
    equity = _avg(c.get("equity"), p.get("equity"))
    income = c.get("net_income")
    sales = c.get("revenue")
    cash = c.get("operating")
    dupont = {
        "margin": _ratio(income, sales),
        "turnover": _ratio(sales, assets),
        "multiplier": _ratio(assets, equity),
    }
    dupont["roe"] = math.prod(dupont.values()) if None not in dupont.values() else None
    required = (
        "assets",
        "liabilities",
        "current_assets",
        "current_liabilities",
        "retained_earnings",
        "ebit",
        "revenue",
    )
    missing = [
        k
        for k in required
        if k not in c or (k in ("assets", "liabilities") and c[k] <= 0)
    ]
    if market_cap is None or market_cap <= 0:
        missing.append("market_cap")
    z = None
    if manufacturing and not missing:
        z = (
            1.2 * (c["current_assets"] - c["current_liabilities"])
            + 1.4 * c["retained_earnings"]
            + 3.3 * c["ebit"]
            + sales
        ) / c["assets"] + 0.6 * market_cap / c["liabilities"]

    def margin(row):
        if row.get("gross_profit") is not None:
            return _ratio(row["gross_profit"], row.get("revenue"))
        cost = _ratio(row.get("cost"), row.get("revenue"))
        return 1 - cost if cost is not None else None

    def liquidity(row):
        return _ratio(row.get("current_assets"), row.get("current_liabilities"))

    issued = c.get("equity_issued")
    roa = _ratio(income, p.get("assets"))
    tests = {
        "资产回报为正": _greater(roa, 0),
        "经营现金流为正": _greater(cash, 0),
        "资产回报改善": _greater(roa, _ratio(p.get("net_income"), old.get("assets"))),
        "经营现金流高于净利": _greater(cash, income),
        "长期债务占比下降": _greater(
            _ratio(p.get("long_term_debt"), _avg(p.get("assets"), old.get("assets"))),
            _ratio(c.get("long_term_debt"), assets),
        ),
        "流动比率提高": _greater(liquidity(c), liquidity(p)),
        "未发行普通股": issued == 0 if issued is not None and issued >= 0 else None,
        "毛利率改善": _greater(margin(c), margin(p)),
        "资产周转改善": _greater(
            _ratio(sales, p.get("assets")), _ratio(p.get("revenue"), old.get("assets"))
        ),
    }
    cash_ratio = _ratio(cash, income)
    goodwill = _ratio(c.get("goodwill"), c.get("equity"))
    risks = []
    if income is not None and income < 0:
        risks.append("年度净利润为负")
    if cash is not None and cash < 0:
        risks.append("经营现金流为负")
    if cash_ratio is not None and cash_ratio < 1:
        risks.append("经营现金流低于正净利润")
    if c.get("equity", 1) <= 0:
        risks.append("期末权益非正")
    if goodwill is not None and goodwill > 0.3:
        risks.append("商誉超过期末权益的 30%")
    if z is not None and z < 1.81:
        risks.append("制造业 Z 值低于 1.81，需复核偿债风险")
    return {
        "dupont": dupont,
        "z": z,
        "z_missing": missing,
        "tests": tests,
        "f": sum(tests.values()) if None not in tests.values() else None,
        "cash_ratio": cash_ratio,
        "goodwill_ratio": goodwill,
        "risks": risks,
    }


def compare(
    db, symbol: str, peers: list[str], as_of: date, latest: dict | None
) -> dict:
    """用户指定同行，以目标股日期及估值口径为锚。只统计正的无量纲倍数。"""
    rows = []
    for code in dict.fromkeys([symbol, *peers]):
        if code == symbol:
            row = latest
        elif latest and latest["body"].get("basis"):
            candidates = _latest_dataset_rows(
                db, code, "估值", 20, as_of=as_of, report_period=latest["business_date"]
            )
            row = next(
                (
                    r
                    for r in candidates
                    if r["body"].get("basis") == latest["body"]["basis"]
                    and _visible(r["body"], as_of)
                ),
                None,
            )
        else:
            row = None
        metrics = {}
        if row:
            for key in MULTIPLES:
                value = number(row["body"].get(key))
                if value is not None and value > 0:
                    metrics[key] = value
        rows.append(
            {
                "symbol": code,
                "provider": row["provider"] if row else None,
                "metrics": metrics,
            }
        )
    stats = {}
    for key in MULTIPLES:
        values = [r["metrics"][key] for r in rows[1:] if key in r["metrics"]]
        if values:
            value = rows[0]["metrics"].get(key)
            stats[key] = {
                "n": len(values),
                "median": median(values),
                "percentile": sum(x <= value for x in values) / len(values)
                if value
                else None,
            }
    return {
        "rows": rows,
        "stats": stats,
        "day": latest["business_date"] if latest else None,
        "basis": latest["body"].get("basis") if latest else None,
    }

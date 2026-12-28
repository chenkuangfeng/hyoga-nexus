"""按本地观测时间读取单股基本面。被覆盖的版本不可回推。"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from ..collection.hongkong import REPORTS
from ..collection.tables import table_columns
from ..market.windows import ZONE
from ..watchlist import _latest_dataset_rows

EVENTS = [
    "股东机构",
    "股东户数",
    "股东增减持",
    "股份质押",
    "股份解禁",
    "回购",
    "资金分档",
    "两融",
    "南向持股",
    "大宗交易",
    "预告快报",
    "调研",
    "研报预测",
    "风险事件",
]
CURRENCIES = {"人民币": "CNY", "港币": "HKD", "港元": "HKD", "美元": "USD"}


def _day(value) -> date | None:
    try:
        stamp = datetime.fromisoformat(str(value))
        return (stamp.astimezone(ZONE) if stamp.tzinfo else stamp).date()
    except ValueError:
        return None


def _visible(body: dict, cutoff: date) -> bool:
    for key in (
        "filing_date",
        "published_at",
        "source_updated_at",
        "publish_date",
        "announcement_date",
        "notice_date",
        "disclosure_date",
        "announce_date",
    ):
        if body.get(key):
            day = _day(body[key])
            if not day or day > cutoff:
                return False
    return True


def reduction_version(market: str, body: dict) -> str | None:
    """仅定位内地减持规则文本。跨版本、主体或交易条件不明时不得推定违规。"""
    if market == "HK" or body.get("side") not in ("减持", "减持股份"):
        return None
    start, end = (_day(body.get(k)) for k in ("start_date", "end_date"))
    if not start or not end or end < start:
        return None
    for since in (date(2025, 3, 27), date(2024, 5, 24)):
        if end >= since:
            return since.isoformat() if start >= since else None
    return None


def valuation(rows: list[dict]) -> dict:
    """最新估值在相同来源、口径有效交易日中的经验分位，非正 PE 不计。"""
    result = {}
    if not rows:
        return result
    latest = rows[0]
    for key in ("pe", "pb"):
        values = {}
        for r in rows:
            if r["provider"] != latest["provider"] or r["body"].get("basis") != latest[
                "body"
            ].get("basis"):
                continue
            try:
                value = Decimal(str(r["body"].get(key)))
            except InvalidOperation:
                continue
            if value.is_finite() and value > 0:
                values.setdefault(r["business_date"], value)
        current = values.get(latest["business_date"])
        result[key] = {
            "samples": len(values),
            "value": str(current) if current else None,
            "percentile": round(
                100 * sum(v <= current for v in values.values()) / len(values), 2
            )
            if current
            else None,
        }
    return result


def _conversion(name: str, body: dict, end: date, target: str, rates: dict) -> dict:
    """存量使用期末当日，流量用期间实收日均值，披露样本数，不外推。"""
    raw = str(body.get("currency") or "").strip().upper()
    source = CURRENCIES.get(raw, raw)
    start = end if name == "资产负债表" else _day(body.get("start_date"))
    method = "closing" if name == "资产负债表" else "observed_mean"
    if source == target:
        return {"method": "original", "rate": "1"}
    if not source or not start or start > end:
        return {"method": "missing_metadata"}
    samples = [
        v
        for (currency, day), v in rates.items()
        if currency == source and start <= day <= end
    ]
    if not samples:
        return {"method": "missing_fx"}
    rate = sum(value for value, _ in samples) / len(samples)
    amounts = {
        key: str(Decimal(str(body[key])) * rate)
        for key, kind in table_columns(name)
        if kind == "numeric" and body.get(key) is not None
    }
    return {
        "method": method,
        "start": start,
        "samples": len(samples),
        "providers": sorted({provider for _, provider in samples}),
        "rate": str(rate),
        "amounts": amounts,
    }


def snapshot(db, symbol: str, as_of: date, report_period: date | None = None) -> dict:
    """单股日终截面。指定报告期仅约束三表和指标，事件及估值独立截至查询日。"""
    market = symbol.split(".")[0]
    target = "HKD" if market == "HK" else "CNY"
    until = datetime.combine(as_of + timedelta(days=1), time.min, ZONE)
    rates = {}
    for r in db.execute(
        """SELECT base,quote,business_date,rate,provider FROM fx_rate
        WHERE business_date<=%s AND updated_at<%s AND fix_at<%s AND (base=%s OR quote=%s)
        ORDER BY fix_at DESC,id DESC""",
        (as_of, until, until, target, target),
    ):
        rate = r["rate"]
        if rate and rate.is_finite() and rate > 0:
            direct = r["quote"] == target
            rates.setdefault(
                (r["base"] if direct else r["quote"], r["business_date"]),
                (rate if direct else 1 / rate, r["provider"]),
            )

    missing = {}

    def disclosed(name: str, row: dict) -> bool:
        body = row["body"]
        if not _visible(body, as_of):
            return False
        if any(
            body.get(key)
            for key in (
                "filing_date",
                "published_at",
                "notice_date",
                "publish_date",
                "announcement_date",
                "disclosure_date",
                "announce_date",
            )
        ):
            return True
        missing[name] = missing.get(name, 0) + 1
        return False

    def read(name, limit, period=None):
        rows = _latest_dataset_rows(
            db, symbol, name, limit, as_of=as_of, report_period=period
        )
        return [r for r in rows if _visible(r["body"], as_of)]

    # 留下已入库但尚未披露的头记录用于阻断关联明细，不向客户端返回。
    raw_headers = _latest_dataset_rows(
        db, symbol, "财报头", 24, as_of=as_of, report_period=report_period
    )
    reports = {"财报头": [r for r in raw_headers if disclosed("财报头", r)]}
    reports.update({name: read(name, 24, report_period) for name in (*REPORTS, "指标")})
    headers = {
        (r["provider"], r["body"].get("report_id"), r["business_date"]): r["body"]
        for r in raw_headers
    }
    for name in REPORTS:
        visible = []
        for row in reports[name]:
            body = row["body"]
            header = headers.get(
                (row["provider"], body.get("report_id"), row["business_date"]), {}
            )
            if not _visible(header, as_of):
                continue
            for key in (
                "currency",
                "standard",
                "start_date",
                "filing_date",
                "published_at",
                "notice_date",
                "period",
            ):
                if header.get(key) and not body.get(key):
                    body[key] = header[key]
            if not disclosed(name, row):
                continue
            visible.append(row)
            row["conversion"] = _conversion(
                name, body, row["business_date"], target, rates
            )
        reports[name] = visible
    reports["指标"] = [r for r in reports["指标"] if disclosed("指标", r)]
    events = {name: read(name, 30) for name in EVENTS}
    events["预告快报"] = [r for r in events["预告快报"] if disclosed("预告快报", r)]
    for r in events["股东增减持"]:
        r["rule_version"] = reduction_version(market, r["body"])
        r["assessment"] = "requires_review"
    history = read("估值", 1250)
    return {
        "symbol": symbol,
        "as_of": as_of,
        "currency": target,
        "reports": reports,
        "events": events,
        "status": "available"
        if any(reports.values())
        else "period_not_disclosed"
        if report_period
        else "no_data",
        "valuation": valuation(history),
        "history": history,
        "missing_filing_dates": missing,
        "revision_history": False,
    }

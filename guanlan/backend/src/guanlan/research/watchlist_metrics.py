"""自选行情的本地财报与板块投影。查询次数不随自选数量增长。"""

from datetime import date

from psycopg import Connection

from ..collection.relations import relations
from .fundamentals import CURRENCIES, _visible


def enrich_watchlist(db: Connection, items: list[dict], today: date) -> None:
    """批量补充当前自选。按报告期选整行，缺项不从旧报告拼接。"""
    by_symbol = {item["symbol"]: item for item in items}
    for item in items:
        item.update(
            revenue=None, net_income=None, report_period=None,
            report_currency=None, industries=[], concepts=[],
        )
    # 仅投影金额和披露元数据，避免把利润表的原始科目传回应用。
    reports = db.execute(
        """SELECT i.symbol, i.business_date, i.revenue, i.net_income,
                  i.extra - 'raw_items' AS detail, h.extra AS header
           FROM income_statement i
           LEFT JOIN financial_report_header h
             ON h.symbol=i.symbol AND h.provider=i.provider
            AND h.report_id=i.report_id AND h.business_date=i.business_date
           WHERE i.symbol=ANY(%s) AND i.business_date<=%s
           ORDER BY i.symbol,i.business_date DESC,i.updated_at DESC,i.id DESC""",
        (list(by_symbol), today),
    )
    for report in reports:
        item = by_symbol[report["symbol"]]
        if item["report_period"] is not None:
            continue
        detail, header = report["detail"], report["header"] or {}
        if not _visible(detail, today) or not _visible(header, today):
            continue
        currency = str(detail.get("currency") or header.get("currency") or "").strip()
        item.update(
            revenue=report["revenue"], net_income=report["net_income"],
            report_period=report["business_date"],
            report_currency=CURRENCIES.get(currency, currency or None),
        )

    # 与股票信息使用相同的目录交集和逐板块最新日期，避免旧成员残留及港股误配。
    targets = {s for s in by_symbol if s.startswith(("SH.", "SZ.", "BJ."))}
    for kind, field in (("行业", "industries"), ("概念", "concepts")):
        rows = relations(
            db, kind, date.min, today, latest=True, local=True, only_symbols=targets
        )
        for row in rows:
            if row["symbol"] in by_symbol and row["subject"] not in by_symbol[row["symbol"]][field]:
                by_symbol[row["symbol"]][field].append(row["subject"])

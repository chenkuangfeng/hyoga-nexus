"""自选行情的本地财报与板块投影。查询次数不随自选数量增长。"""

from datetime import date

from psycopg import Connection

from ..collection.tables import table_name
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
    for dataset, field in (("同花顺行业成员", "industries"), ("同花顺概念成员", "concepts")):
        table = table_name(dataset)
        rows = db.execute(
            f"""WITH recent AS (
                  SELECT subject,max(business_date) AS day FROM "{table}"
                  WHERE provider='ths' AND business_date<=%s GROUP BY subject
                )
                SELECT DISTINCT a.symbol,t.subject FROM "{table}" t
                JOIN recent r ON r.subject=t.subject AND r.day=t.business_date
                JOIN a_share a ON split_part(a.symbol,'.',2)=lpad(t.record_id,6,'0')
                WHERE t.provider='ths' AND a.symbol=ANY(%s) AND t.record_id ~ '^[0-9]{{1,6}}$'
                ORDER BY a.symbol,t.subject""",
            (today, list(by_symbol)),
        )
        for row in rows:
            by_symbol[row["symbol"]][field].append(row["subject"])

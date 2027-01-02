"""同花顺板块关系的只读投影。原表分别按股票或整板更新，反查从不写入整板名单。"""

from datetime import date, datetime
from typing import Literal

from psycopg import Connection

from .query import browse_scope
from .tables import table_name

Kind = Literal["行业", "概念"]


def relations(
    db: Connection,
    kind: Kind,
    start: date,
    end: date,
    *,
    latest: bool = False,
    at: datetime | None = None,
    local: bool = False,
    subject: str | None = None,
    stock_code: str | None = None,
    only_symbols: set[str] | None = None,
) -> list[dict]:
    """返回观测日、板块和成员。latest 取截止日快照，否则逐日独立合并。

    local 仅供原本按名录读取完整名单的选股和自选使用。反查始终限制到已授权股票。
    先按股票选最新记录再展开概念，防止撤销关系残留。正查按板块选最新整批。
    only_symbols 只缩小返回范围，空集不查。整板最新日期必须包含非目标成员。
    """
    if kind not in ("行业", "概念"):
        raise ValueError("invalid_input")
    if only_symbols is not None and not only_symbols:
        return []
    direct = f"同花顺{kind}成员"
    reverse = f"同花顺个股{kind}"
    full = browse_scope(db, direct, "", start, end, 1)
    stocks = browse_scope(db, reverse, "", start, end, 1)
    directory = browse_scope(db, "同花顺板块目录", "", start, end, 1)
    allowed = None if local else full["subjects"] if full else []
    symbols = stocks["symbols"] if stocks else []
    if only_symbols is not None:
        symbols = [s for s in symbols if s in only_symbols]
    if allowed == [] and not symbols:
        return []
    args = {
        "lo": start if local or not full else full["lo"],
        "hi": end if local or not full else full["hi"],
        "from": stocks["lo"] if stocks else start,
        "to": stocks["hi"] if stocks else end,
        "directory_start": directory["lo"] if directory else None,
        "directory_end": directory["hi"] if directory else None,
        "category": "industry" if kind == "行业" else "concept",
        "allowed": allowed,
        "symbols": symbols,
        "at": at,
        "latest": latest,
        "subject": subject,
        "stock": stock_code,
        "codes": sorted({s[-6:] for s in only_symbols}) if only_symbols else None,
        "targets": sorted(only_symbols) if only_symbols else None,
    }
    if kind == "行业":
        expand = "SELECT business_date,symbol,sector_l2 AS label, NULL::text AS code FROM picked"
    else:
        expand = """SELECT business_date,symbol,item->>'name' AS label,item->>'code' AS code
                    FROM picked CROSS JOIN LATERAL jsonb_array_elements(
                        extra->'original'->'概念映射') item"""
    # latest 时跨日只保留较新的方向。同日冲突不配对代码，未被正查覆盖的成员显式标记。
    return db.execute(
        f"""
        WITH raw_full AS NOT MATERIALIZED (
            SELECT business_date,subject,board_code,name,change_pct,
                   coalesce(stock_code,lpad(record_id,6,'0')) AS stock_code
            FROM {table_name(direct)}
            WHERE market='SH' AND provider='ths' AND business_date BETWEEN %(lo)s AND %(hi)s
              AND (%(allowed)s::text[] IS NULL OR subject=ANY(%(allowed)s::text[]))
              AND (%(subject)s::text IS NULL OR subject=%(subject)s)
              AND (%(at)s::timestamptz IS NULL OR updated_at<=%(at)s)
        ), board_days AS (
            -- 即使新批次不再包含任何自选股，也要让旧归属失效。
            SELECT subject,max(business_date) AS newest
            FROM raw_full WHERE %(latest)s GROUP BY subject
        ), whole AS (
            SELECT r.* FROM raw_full r LEFT JOIN board_days d USING(subject)
            WHERE (NOT %(latest)s OR r.business_date=d.newest)
              AND (%(codes)s::text[] IS NULL OR r.stock_code=ANY(%(codes)s::text[]))
        ), raw_stock AS (
            SELECT symbol,business_date,{"sector_l2" if kind=="行业" else "extra"},max(business_date) OVER (PARTITION BY symbol) AS newest
            FROM {table_name(reverse)}
            WHERE provider='ths' AND symbol=ANY(%(symbols)s::text[])
              AND business_date BETWEEN %(from)s AND %(to)s
              AND (%(stock)s::text IS NULL OR right(symbol,6)=%(stock)s)
              AND (%(at)s::timestamptz IS NULL OR updated_at<=%(at)s)
        ), picked AS (
            SELECT * FROM raw_stock WHERE NOT %(latest)s OR business_date=newest
        ), mapping AS (
            SELECT business_date,name,min(board_code) AS code
            FROM public_ths_directory
            WHERE provider='ths' AND board_type=%(category)s
              AND business_date BETWEEN %(directory_start)s::date AND %(directory_end)s::date
              AND (%(at)s::timestamptz IS NULL OR updated_at<=%(at)s)
            GROUP BY business_date,name HAVING count(DISTINCT board_code)=1
        ), expanded AS ({expand}), inverse AS (
            SELECT DISTINCT e.business_date,e.symbol,right(e.symbol,6) AS stock_code,
                   e.label AS subject,coalesce(e.code,m.code) AS board_code
            FROM expanded e LEFT JOIN mapping m ON m.business_date=e.business_date AND m.name=e.label
            WHERE nullif(e.label,'') IS NOT NULL AND (%(subject)s::text IS NULL OR e.label=%(subject)s)
        ), combined AS (
            SELECT coalesce(w.subject,i.subject) AS subject,coalesce(w.stock_code,i.stock_code) AS stock_code,
                   coalesce(w.board_code,i.board_code) AS board_code,coalesce(w.business_date,i.business_date) AS business_date,
                   i.symbol,w.name,w.change_pct,
                   CASE WHEN w.subject IS NULL THEN 'reverse' WHEN i.subject IS NULL THEN 'direct' ELSE 'both' END AS method
            FROM whole w FULL JOIN inverse i
              ON w.business_date=i.business_date AND w.subject=i.subject AND w.stock_code=i.stock_code
              AND (w.board_code=i.board_code OR w.board_code IS NULL OR i.board_code IS NULL)
        )
        SELECT c.business_date,c.subject,c.board_code,c.stock_code,c.stock_code AS record_id,
               coalesce(c.symbol,a.symbol) AS symbol,coalesce(c.name,a.name) AS name,c.change_pct,c.method
        FROM combined c LEFT JOIN a_share a ON right(a.symbol,6)=c.stock_code
        LEFT JOIN board_days b ON b.subject=c.subject
        WHERE (%(stock)s::text IS NULL OR c.stock_code=%(stock)s)
          AND (%(targets)s::text[] IS NULL OR coalesce(c.symbol,a.symbol)=ANY(%(targets)s::text[]))
          AND (NOT %(latest)s OR NOT EXISTS (
              SELECT FROM picked p WHERE right(p.symbol,6)=c.stock_code AND p.business_date>c.business_date))
          AND (b.newest IS NULL OR b.newest<=c.business_date)
        ORDER BY c.subject,c.stock_code,c.method
    """,
        args,
    ).fetchall()


def member_snapshot(
    db: Connection, kind: Kind, subject: str, day: date, code: str | None = None
) -> dict:
    """截至指定日的可见成员。明示局部覆盖，不把无法映射的名称强配给指定代码。"""
    rows = relations(db, kind, date.min, day, latest=True, subject=subject)
    if code:
        rows = [r for r in rows if r["board_code"] == code]
    methods = {r["method"] for r in rows}
    if not rows:
        coverage = "empty"
    elif len({r["board_code"] for r in rows}) > 1:
        coverage = "conflict"
    elif methods == {"reverse"}:
        coverage = "partial"
    elif "reverse" in methods:
        coverage = "conflict"
    else:
        coverage = "complete"
    return {"coverage": coverage, "members": rows}

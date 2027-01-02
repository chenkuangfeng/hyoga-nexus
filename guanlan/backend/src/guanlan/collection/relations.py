"""逐股成员关系与退出历史的只读投影。"""

from datetime import date, datetime
from itertools import groupby
from typing import Literal

from psycopg import Connection

from .query import browse_scope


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
    """按上海观测时间还原有效区间。非最新模式逐日展开，供复盘关联。"""
    if kind not in ("行业", "概念"):
        raise ValueError("invalid_input")
    scope = browse_scope(db, kind + "成员", "", start, end, 1) if not local else None
    if not local and (not scope or not scope["symbols"]):
        return []
    symbols = set(scope["symbols"]) if scope else only_symbols
    if only_symbols is not None:
        symbols = symbols & only_symbols
    lo, hi = (scope["lo"], scope["hi"]) if scope else (start, end)
    if hi < lo or symbols == set():
        return []
    return db.execute(
        """
        SELECT CASE WHEN %(latest)s THEN i.business_date ELSE d::date END business_date,
            i.subject,i.board_code,i.record_id stock_code,i.record_id,i.symbol,a.name,
            NULL::numeric change_pct,'reverse'::text method
        FROM board_intervals i LEFT JOIN a_share a ON a.symbol=i.symbol
        CROSS JOIN LATERAL generate_series(
            CASE WHEN %(latest)s THEN %(hi)s::date ELSE greatest(i.business_date,%(lo)s::date) END::timestamp,
            %(hi)s::timestamp,interval '1 day') d
        WHERE i.board_type=%(category)s AND i.provider='ths'
          AND i.business_date<=%(hi)s AND (i.exit_date IS NULL OR i.exit_date>%(lo)s OR %(at)s::timestamptz IS NOT NULL)
          AND i.created_at < least((d+interval '1 day') AT TIME ZONE 'Asia/Shanghai',%(at)s::timestamptz)
          AND (i.deleted_at IS NULL OR i.deleted_at >= least((d+interval '1 day') AT TIME ZONE 'Asia/Shanghai',%(at)s::timestamptz))
          AND (%(subject)s::text IS NULL OR i.subject=%(subject)s)
          AND (%(stock)s::text IS NULL OR i.record_id=%(stock)s)
          AND (%(symbols)s::text[] IS NULL OR i.symbol=ANY(%(symbols)s))
        ORDER BY i.subject,i.record_id,d""",
        dict(
            latest=latest,
            lo=lo,
            hi=hi,
            at=at,
            subject=subject,
            stock=stock_code,
            symbols=sorted(symbols) if symbols else None,
            category="industry" if kind == "行业" else "concept",
        ),
    ).fetchall()


def member_snapshot(
    db: Connection, kind: Kind, subject: str, day: date, code: str | None = None
) -> dict:
    """截至指定日的可见成员。明示局部覆盖，不把无法映射的名称强配给指定代码。"""
    rows = relations(db, kind, date.min, day, latest=True, subject=subject)
    if code:
        rows = [r for r in rows if r["board_code"] == code]
    if not rows:
        coverage = "empty"
    elif len({r["board_code"] for r in rows}) > 1:
        coverage = "conflict"
    else:
        coverage = "partial"
    return {"coverage": coverage, "members": rows}


def changes(db, category, end, subjects=None):
    """按实际观测顺序应用加入和退出，返回按日倒序的变动板块，含最后一人退出后的空集。"""
    rows = db.execute(
        """
        SELECT subject,record_id,created_at,deleted_at,business_date,exit_date
        FROM board_intervals WHERE provider='ths' AND board_type=%s AND business_date<=%s
          AND (%s::text[] IS NULL OR subject=ANY(%s))
        """,
        (category, end, subjects, subjects),
    )
    events = []
    for r in rows:
        key = (r["subject"], r["record_id"])
        events.append((r["business_date"], r["created_at"], 1, *key))
        if r["exit_date"] and r["exit_date"] <= end:
            events.append((r["exit_date"], r["deleted_at"], 0, *key))

    state = {}
    result = []
    for day, batch in groupby(sorted(events), key=lambda e: e[0]):
        touched = set()
        for _, _, joined, name, code in batch:
            codes = state.setdefault(name, set())
            if joined:
                codes.add(code)
            else:
                codes.discard(code)
            touched.add(name)
        result.extend(
            dict(subject=name, business_date=day, codes=sorted(state[name]))
            for name in sorted(touched)
        )
    return result[::-1]

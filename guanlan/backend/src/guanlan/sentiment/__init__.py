"""轻量情绪只消费交易所当日汇总及公共榜单，不读取自选行情。"""

from collections import Counter
from datetime import date, timedelta

from psycopg import Connection

from ..collection.query import browse_scope
from ..collection.tables import table_name
from ..review.source import Source
from .promotion import promotions

POOLS = ("涨停", "炸板", "跌停", "昨日涨停", "强势", "次新")


def _rows(
    db: Connection, dataset: str, market: str, day: date, *, lookback: int = 0
) -> list[dict]:
    """沿用数据中心计划范围，一次读取指定窗口全部记录，避免分页截断。"""
    scope = browse_scope(db, dataset, "", day - timedelta(days=lookback), day, 1)
    if not scope or market not in scope["markets"] or scope["lo"] > scope["hi"]:
        return []
    return db.execute(
        f"""SELECT * FROM "{table_name(dataset)}"
            WHERE market=%s AND business_date BETWEEN %s AND %s
            AND (cardinality(%s::text[])=0 OR symbol=ANY(%s))
            ORDER BY id DESC""",
        (market, scope["lo"], scope["hi"], scope["symbols"], scope["symbols"]),
    ).fetchall()


def breadth(row: dict) -> dict:
    """上涨占比仅使用方向可判定样本，汇总字段缺失时保留缺口。"""
    counts = [row[k] for k in ("up", "flat", "down")]
    valid = sum(counts) if all(n is not None and n >= 0 for n in counts) else None
    total = row["total"]
    if total is not None and valid is not None and valid > total:
        valid = None
    return {
        **{k: row[k] for k in ("up", "flat", "down", "total", "amount", "provider")},
        "valid": valid,
        "up_ratio": row["up"] / valid if valid else None,
        "gap": "涨跌统计不完整或不一致"
        if valid is None
        else "无有效样本"
        if not valid
        else "预期样本未知"
        if total is None
        else "部分样本缺少有效涨跌方向"
        if valid < total
        else None,
    }


def boards(rows: list[dict]) -> dict:
    """以来源池型判定收盘状态。缺榜无法区分空池与未采集，不推算两率。"""
    pools = {key: {} for key in POOLS}
    for row in rows:
        if row["pool"] in pools:
            pools[row["pool"]].setdefault(
                row["security_id"],
                {
                    k: row[k]
                    for k in (
                        "security_id",
                        "industry",
                        "change_pct",
                        "streak",
                        "prev_streak",
                        "break_count",
                        "amount",
                        "provider",
                    )
                },
            )
    sealed, broken = pools["涨停"], pools["炸板"]
    gap = None
    if not sealed or not broken:
        gap = "涨停或炸板池无记录，无法确认触板总数"
    elif sealed.keys() & broken.keys():
        gap = "涨停与炸板池存在重复证券"
    touched = None if gap else len(sealed) + len(broken)
    levels = Counter(r["streak"] for r in sealed.values() if (r["streak"] or 0) > 0)
    return {
        "pools": {key: list(items.values()) for key, items in pools.items()},
        "ladder": [
            {"level": n, "count": levels[n]} for n in sorted(levels, reverse=True)
        ],
        "unclassified": len(sealed) - sum(levels.values()),
        "touched": touched,
        "seal_ratio": len(sealed) / touched if touched else None,
        "break_ratio": len(broken) / touched if touched else None,
        "gap": gap,
    }


def _progress(db: Connection, market: str, day: date, rows: list[dict]) -> dict:
    """日历不明或休市时不跨日猜测，前日榜单仍受计划可见范围限制。"""
    calendar = {
        row["business_date"]: row for row in _rows(db, "日历", market, day, lookback=31)
    }
    today = calendar.get(day)
    prior = today and today["prev_trade_date"]
    if today and today["is_open"] and prior is None:
        # 部分来源只有逐日开市标记，必须从当日连续回溯，禁止跳过未知日期。
        cursor = day - timedelta(days=1)
        while cursor in calendar and calendar[cursor]["is_open"] is False:
            cursor -= timedelta(days=1)
        if cursor in calendar and calendar[cursor]["is_open"]:
            prior = cursor
    previous = None
    groups = []
    if not today or today["is_open"] is None:
        gap = "缺少当日交易日历"
    elif not today["is_open"]:
        gap = "当日休市"
    elif (
        not prior
        or prior >= day
        or any(
            (prior < d < day and row["is_open"])
            or (d == prior and row["is_open"] is False)
            for d, row in calendar.items()
        )
    ):
        gap = "缺少有效的前交易日"
    else:
        previous = prior
        groups = promotions(_rows(db, "六类池", market, prior), rows)
        gap = None if groups else "缺少前交易日涨停池"
    return {"previous": previous, "groups": groups, "gap": gap}


def snapshot(db: Connection, market: str, day: date) -> dict:
    """按交易所和日期返回本地轻量快照，排除非全市场样本的自定义汇总。"""
    summary = next(
        (
            r
            for r in _rows(db, "市场汇总", market, day)
            if r["universe_id"] == f"{market}_ALL"
        ),
        None,
    )
    rows = [] if market == "HK" else Source(db, market, day).classified_pools(start=day)
    return {
        "market": market,
        "day": day,
        "mode": "lightweight",
        "version": "2",
        "breadth": breadth(summary) if summary else None,
        "boards": None if market == "HK" else boards(rows),
        "progress": None if market == "HK" else _progress(db, market, day, rows),
    }

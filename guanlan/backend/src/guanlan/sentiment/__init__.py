"""轻量情绪只消费交易所当日汇总及公共榜单，不读取自选行情。"""

from collections import Counter
from datetime import date

from psycopg import Connection

from ..collection.query import browse_scope
from ..collection.tables import table_name

POOLS = ("涨停", "炸板", "跌停", "昨日涨停", "强势", "次新")


def _rows(db: Connection, dataset: str, market: str, day: date) -> list[dict]:
    """沿用数据中心计划范围，一次读取单日全部榜单，避免分页截断。"""
    scope = browse_scope(db, dataset, "", day, day, 1)
    if not scope or market not in scope["markets"] or scope["lo"] > scope["hi"]:
        return []
    return db.execute(
        f"""SELECT * FROM "{table_name(dataset)}"
            WHERE market=%s AND business_date=%s
            AND (cardinality(%s::text[])=0 OR symbol=ANY(%s))
            ORDER BY id DESC""",
        (market, day, scope["symbols"], scope["symbols"]),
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
    return {
        "market": market,
        "day": day,
        "mode": "lightweight",
        "version": "1",
        "breadth": breadth(summary) if summary else None,
        "boards": None if market == "HK" else boards(_rows(db, "六类池", market, day)),
    }

"""在数据库按供应商原子分配时隙，兼容分组任务与原有日线同步。"""

from psycopg import Connection

from .contracts import SourceError


def reserve(db: Connection, vendor: str, rate: int) -> bool:
    """冷却时拒绝，时隙尚未到达返回 False；调用者需释放事务后等待。"""
    if db.execute(
        "SELECT 1 FROM source_cooldown WHERE vendor=%s AND retry_at>clock_timestamp()",
        (vendor,),
    ).fetchone():
        raise SourceError("rate_limited")
    return bool(
        db.execute(
            """INSERT INTO collection_pace VALUES(%s,clock_timestamp()+make_interval(secs=>%s))
        ON CONFLICT(vendor) DO UPDATE SET next_at=excluded.next_at
        WHERE collection_pace.next_at<=clock_timestamp() RETURNING vendor""",
            (vendor, 60 / rate),
        ).fetchone()
    )


def cooldown(db: Connection, vendor: str, seconds: float) -> None:
    """持久化更长的限流窗口，避免后续任务覆盖较晚的恢复时间。"""
    db.execute(
        """INSERT INTO source_cooldown(vendor,retry_at)
        VALUES (%s, now() + make_interval(secs => %s))
        ON CONFLICT(vendor) DO UPDATE SET retry_at =
        greatest(source_cooldown.retry_at, excluded.retry_at)""",
        (vendor, seconds),
    )

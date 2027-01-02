"""供展示层批量解析本地证券名称，不参与历史信号计算。"""

from psycopg import Connection


def security_names(db: Connection, symbols: list[str]) -> dict[str, str]:
    """从独立表 security_master 补全证券名称。"""
    if not symbols:
        return {}
    rows = db.execute(
        """SELECT symbol, name FROM security_directory WHERE symbol = ANY(%s)""",
        (symbols,),
    ).fetchall()
    return {r["symbol"]: r["name"] for r in rows if r["name"]}

"""隔离库日线样本。使用生产的合并与分区发布接口。"""

from datetime import timedelta


def bars(db, symbol, start, n, **values):
    stamp = db.execute("SELECT now() AS stamp").fetchone()["stamp"]
    rows = [
        {
            "fetched_at": stamp,
            "symbol": symbol,
            "day": start + timedelta(days=i),
            "provider": "csv",
            "currency": "CNY",
            "adjust": "none",
            "opening": 10,
            "high": 32,
            "low": 5,
            "closing": 12,
            "job_id": 1,
            **{k: v(i) if callable(v) else v for k, v in values.items()},
        }
        for i in range(n)
    ]
    db.merge("daily_bar", rows)


def revise(db, statement):
    """模拟上游修订和人为缺口，只编辑 DuckDB 隔离样本。"""
    table = "security_status" if "security_status" in statement else "daily_bar"
    day = "business_date" if table == "security_status" else "day"
    con = db._relation(table, write=True)
    action = statement.split()[0]
    changed = con.execute(
        statement.replace(table, "work_" + table)
        + f" RETURNING '{action}',symbol,{day}"
    ).fetchall()
    db._mark(table, changed)

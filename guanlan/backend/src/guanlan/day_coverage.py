"""年度分区日期索引。每位对应自元旦起的一个自然日，日历和上市边界由调用方应用。"""

from datetime import date

FILTERS = {
    "daily_bar": ("day", "adjust='none'"),
    "security_status": ("business_date", "suspended"),
}


def encode(period: date, days: list[date] | None) -> bytes:
    """编码整年实收日期，空位图与未索引的 NULL 分开存储。"""
    mask = 0
    for day in days or ():
        mask |= 1 << (day - period).days
    return mask.to_bytes(46, "little")


def _index_year(db, table, period, files):
    """旧清单只读一次完整年度，发布时核对文件身份，避免给替换后的文件写旧索引。"""
    column, condition = FILTERS[table]
    members = [r["symbol"] for r in files]
    last = date(period.year, 12, 31)
    days = {
        r["symbol"]: r["days"]
        for r in db.facts(
            table,
            f"""SELECT symbol, list({column}) AS days FROM {table}
            WHERE symbol=ANY(?) AND {condition} AND {column} BETWEEN ? AND ?
            GROUP BY symbol""",
            (members, period, last),
            symbols=members,
            lo=period,
            hi=last,
        )
    }
    for row in files:
        row["covered_days"] = encode(period, days.get(row["symbol"]))
    db.execute(
        """UPDATE parquet_file p SET covered_days=v.mask
        FROM unnest(%s::text[], %s::bytea[]) v(id,mask)
        WHERE p.file_id=v.id AND p.covered_days IS NULL""",
        ([r["file_id"] for r in files], [r["covered_days"] for r in files]),
    )


def subtract(db, needs: dict[str, int], first: date, end: date) -> None:
    """从以 first 为原点的缺口扣除不复权日线和停牌。仅复用当前清单中的文件。"""
    files = list(
        db.execute(
            """SELECT dataset,symbol,period,file_id,covered_days FROM parquet_file
        WHERE dataset IN ('daily_bar','security_status') AND symbol=ANY(%s)
        AND latest>=%s AND period<=%s""",
            (list(needs), first, end),
        )
    )
    missing = {}
    for row in files:
        if row["covered_days"] is None:
            missing.setdefault((row["dataset"], row["period"]), []).append(row)
    for (table, period), group in missing.items():
        _index_year(db, table, period, group)
    for row in files:
        offset = (row["period"] - first).days
        mask = int.from_bytes(row["covered_days"], "little")
        needs[row["symbol"]] &= ~(mask << offset if offset >= 0 else mask >> -offset)

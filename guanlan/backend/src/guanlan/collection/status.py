"""按业务范围从年度文件获取已确认的停牌记录。"""


def suspensions(db, symbols, start, end):
    """返回停牌证券和日期对。空范围不扫描文件，未知状态不算停牌。"""
    if not symbols or not start or not end:
        return set()
    return {
        (r["symbol"], r["business_date"])
        for r in db.facts(
            "security_status",
            """SELECT symbol,business_date FROM security_status
            WHERE suspended AND symbol=ANY(?) AND business_date BETWEEN ? AND ?""",
            (symbols, start, end),
            symbols=symbols,
            lo=start,
            hi=end,
        )
    }

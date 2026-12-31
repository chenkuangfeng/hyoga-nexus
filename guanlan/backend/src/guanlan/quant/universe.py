"""数据集选股。自选按任务快照，事件和成分按样本日计算。"""

from bisect import bisect_left

import numpy as np
from fastapi import HTTPException

from .configuration import Pool


def freeze_pool(db, pool):
    """把自选或分组转换为稳定的代码集合，空名单拒绝执行。"""
    if pool.scope != "watch":
        return pool
    rows = (
        db.execute(
            "SELECT DISTINCT symbol FROM watchlist_item_group WHERE group_id=ANY(%s) ORDER BY symbol",
            (pool.groups,),
        )
        if pool.groups
        else db.execute("SELECT symbol FROM watchlist_item ORDER BY symbol")
    )
    symbols = [
        r["symbol"] for r in rows if r["symbol"].startswith(("SH.", "SZ.", "BJ."))
    ]
    if not symbols:
        raise HTTPException(422, "invalid_input")
    return Pool(scope="symbols", symbols=symbols, age=pool.age)


def dragon_mask(db, frame, days):
    """事件有效区间为 [上榜日, 第 N 个后续开市日)，包含首个样本之前仍有效的事件。"""
    dates = frame.index.tolist()
    mask = np.zeros(frame.shape, dtype=bool)
    rows = db.execute(
        """WITH calendar AS (
        SELECT market,business_date,lead(business_date,%s) OVER
        (PARTITION BY market ORDER BY business_date) AS expires
        FROM trade_calendar WHERE is_open AND business_date<=%s)
        SELECT DISTINCT security_id,business_date,expires FROM calendar
        JOIN lhb_event USING(market,business_date)
        WHERE expires IS NULL OR expires>%s""",
        (days, dates[-1], dates[0]),
    )
    for row in rows:
        symbol = row["security_id"]
        if symbol in frame:
            start = bisect_left(dates, row["business_date"])
            end = bisect_left(dates, row["expires"]) if row["expires"] else len(dates)
            mask[start:end, frame.columns.get_loc(symbol)] = True
    return mask

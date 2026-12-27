"""回测只单向读取已冻结的当日评分；评分模块不依赖本包。"""

from datetime import date

from ..warehouse import WarehouseConnection

HORIZONS = (1, 3, 5, 10, 20)


def score_samples(
    db: WarehouseConnection,
    version: str,
    start: date,
    end: date,
    lower: float,
    upper: float,
):
    """流式提供闭区间分数样本，供后续收益、胜率、回撤与样本数统计。"""
    yield from db.stream_facts(
        "technical_score",
        """SELECT symbol,day,total FROM technical_score
        WHERE version=? AND day BETWEEN ? AND ? AND total BETWEEN ? AND ?
        ORDER BY symbol,day""",
        (version, start, end, lower, upper),
        lo=start,
        hi=end,
    )

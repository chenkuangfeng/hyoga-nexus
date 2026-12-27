"""回测只单向读取已冻结的当日评分；评分模块不依赖本包。"""

from datetime import date

from psycopg import Connection

HORIZONS = (1, 3, 5, 10, 20)


def score_samples(
    db: Connection, version: str, start: date, end: date, lower: float, upper: float
):
    """流式提供闭区间分数样本，供后续收益、胜率、回撤与样本数统计。"""
    with db.cursor(name="score_samples") as cursor:
        cursor.execute(
            """SELECT symbol,day,total FROM technical_score
          WHERE version=%s AND day BETWEEN %s AND %s AND total BETWEEN %s AND %s
          ORDER BY symbol,day""",
            (version, start, end, lower, upper),
        )
        yield from cursor

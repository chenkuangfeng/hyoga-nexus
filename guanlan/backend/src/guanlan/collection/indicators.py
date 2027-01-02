"""只用本地不复权日线推导指标，按交易日正序计算，禁止未来数据进入历史输出。"""

from math import sqrt
from statistics import fmean

from psycopg import Connection

from ..scoring.config import Params
from .chips import VERSION, aligned, chips
from .tet import Window


def advance(state: dict, bars: list[dict], params: Params) -> dict:
    """对最后一条有效日线递推一次。调用方保留足够的滚动窗口和独立股票状态。"""
    n = state["count"] = state.get("count", 0) + 1
    close = bars[-1]["closing"]
    # 批量历史读取时均线和布林带已经由 DuckDB 窗口算出。单步评分沿用自定义参数。
    row = bars[-1].get("rolling", {}).copy()
    for period in () if "rolling" in bars[-1] else params.ma:
        if n >= period:
            row[f"ma{period}"] = fmean(b["closing"] for b in bars[-period:])
    period, multiple = params.boll
    if "rolling" not in bars[-1] and n >= period:
        values = [b["closing"] for b in bars[-period:]]
        mid = fmean(values)
        width = multiple * sqrt(fmean((x - mid) ** 2 for x in values))
        row.update(boll_upper=mid + width, boll_mid=mid, boll_lower=mid - width)
    fast, slow, signal = params.macd
    for key, span in (("fast", fast), ("slow", slow)):
        old = state.get(key, close)
        state[key] = old + (close - old) * 2 / (span + 1)
    dif = state["fast"] - state["slow"]
    dea = state.get("dea", 0)
    state["dea"] = dea = dea + (dif - dea) * 2 / (signal + 1)
    if n >= slow + signal - 1:
        row.update(dif=dif, dea=dea, macd=params.macd_multiplier * (dif - dea))
    period, ks, ds = params.kdj
    if n >= period:
        recent = bars[-period:]
        low = min(b["low"] for b in recent)
        high = max(b["high"] for b in recent)
        rsv = 100 * (close - low) / (high - low) if high > low else params.kdj_flat
        state["k"] = k = ((ks - 1) * state.get("k", params.kdj_initial) + rsv) / ks
        state["d"] = d = ((ds - 1) * state.get("d", params.kdj_initial) + k) / ds
        row.update(k=k, d=d, j=3 * k - 2 * d)
    if n > 1:
        delta = close - bars[-2]["closing"]
        for key, value in (("gain", max(delta, 0)), ("loss", max(-delta, 0))):
            old = state.get(key, 0)
            state[key] = old + (value - old) / min(n - 1, params.rsi)
        if n > params.rsi:
            total = state["gain"] + state["loss"]
            row["rsi"] = 100 * state["gain"] / total if total else params.rsi_flat
    return row


def technical(bars: list[dict]):
    """保留采集表原有输出契约，包括全平时不写入 RSI。"""
    state = {}
    params = Params()
    for i in range(len(bars)):
        row = advance(state, bars[max(0, i - 59) : i + 1], params)
        row.pop("ma60", None)
        rsi = row.pop("rsi", None)
        if rsi is not None and state["gain"] + state["loss"]:
            row["rsi14"] = rsi
        yield row


def register_indicators(con):
    """按证券调用同一递推内核。DuckDB 只向业务层返回请求窗口的指标行。"""
    from .tables import table_columns

    columns = {
        k: ("BIGINT" if kind == "bigint" else "DOUBLE")
        for k, kind in table_columns("技术指标")
        if k not in ("security_id", "trade_date")
    }

    def evaluate(bars, start):
        for b in bars:
            b["rolling"] = {
                k: b[k] for k in ("ma5", "ma10", "ma20") if b[k] is not None
            }
            if b["ma20"] is not None:
                mid = b["ma20"]
                width = b["width"]
                b["rolling"].update(
                    boll_mid=mid, boll_upper=mid + width, boll_lower=mid - width
                )
        values = technical(bars)
        return [
            {"day": bar["day"], **{k: row.get(k) for k in columns}}
            for bar, row in zip(bars, values, strict=True)
            if bar["day"] >= start and row
        ]

    con.create_function(
        "technical_series",
        evaluate,
        [
            "STRUCT(day DATE, opening DOUBLE, high DOUBLE, low DOUBLE, closing DOUBLE, turnover DOUBLE, ma5 DOUBLE, ma10 DOUBLE, ma20 DOUBLE, width DOUBLE)[]",
            "DATE",
        ],
        "STRUCT(day DATE," + ",".join(f"{k} {t}" for k, t in columns.items()) + ")[]",
    )


def series(db, symbols, dataset, start, end, limit=None):
    """DuckDB 按证券预热，MA 与布林带仅取截至当日的完整窗口，递推指标按日正序计算。"""
    if dataset == "筹码分布":
        histories = aligned(db, symbols, end, limit)
        # 停牌不能挤占 120 个有效日，边界截断时补齐受影响标的的历史。
        if limit:
            retry = [
                s
                for s, bars in histories.items()
                if len(bars) >= limit and any(r["status"] == "suspended" for r in bars)
            ]
            if retry:
                histories.update(aligned(db, retry, end))
        return [
            {"symbol": symbol, "point": {"day": bar["day"], **point}}
            for symbol, bars in sorted(histories.items())
            for bar, point in zip(bars, chips(bars, output_from=start), strict=True)
            if point
        ]
    return db.facts(
        "daily_bar",
        """
        WITH bars AS (
          SELECT symbol,day,opening::DOUBLE AS opening,high::DOUBLE AS high,low::DOUBLE AS low,
                 closing::DOUBLE AS closing,turnover::DOUBLE AS turnover FROM daily_bar
          WHERE symbol=ANY(?) AND day<=? AND adjust='none'
          QUALIFY row_number() OVER (PARTITION BY symbol ORDER BY day DESC)<=?),
        rolling AS (
          SELECT *,CASE WHEN count(*) OVER w5=5 THEN avg(closing) OVER w5 END AS ma5,
                 CASE WHEN count(*) OVER w10=10 THEN avg(closing) OVER w10 END AS ma10,
                 CASE WHEN count(*) OVER w20=20 THEN avg(closing) OVER w20 END AS ma20,
                 2*stddev_pop(closing) OVER w20 AS width
          FROM bars WINDOW
            w5 AS (PARTITION BY symbol ORDER BY day ROWS BETWEEN 4 PRECEDING AND CURRENT ROW),
            w10 AS (PARTITION BY symbol ORDER BY day ROWS BETWEEN 9 PRECEDING AND CURRENT ROW),
            w20 AS (PARTITION BY symbol ORDER BY day ROWS BETWEEN 19 PRECEDING AND CURRENT ROW))
        SELECT * FROM (SELECT symbol,unnest(technical_series(list(struct_pack(day,opening,high,low,closing,turnover,ma5,ma10,ma20,width)
               ORDER BY day),?)) AS point FROM rolling GROUP BY symbol) grouped ORDER BY symbol,point.day
        """,
        (symbols, end, limit or 2147483647, start),
        symbols=symbols,
        hi=end,
    )


def derive(db: Connection, window: Window):
    """取单个自选股截至窗口末日的日线预热，返回窗口内有有效指标的行。"""
    (symbol,) = window.symbols
    # 在调用方释放数据库连接前完成查询，迭代时只投影已取回的结果。
    points = series(db, [symbol], window.dataset, window.start, window.end)
    if window.dataset == "筹码分布":
        # 历史状态修订使原有记录失效时，用显式缺失标记替换旧值，避免继续展示旧成本。
        valid = {r["point"]["day"] for r in points}
        prior = db.facts(
            "chip_daily",
            """SELECT business_date FROM chip_daily
            WHERE symbol=? AND provider='local' AND business_date BETWEEN ? AND ?""",
            (symbol, window.start, window.end),
            symbols={symbol},
            lo=window.start,
            hi=window.end,
        )
        points.extend(
            {
                "point": {
                    "day": r["business_date"],
                    "algorithm": VERSION,
                    "missing": "unavailable",
                }
            }
            for r in prior
            if r["business_date"] not in valid
        )
        points.sort(key=lambda r: r["point"]["day"])
    return (
        {
            "security_id": symbol,
            "trade_date": str(point["day"]),
            **{k: v for k, v in point.items() if k != "day" and v is not None},
        }
        for point in (row["point"] for row in points)
    )


def chip_ranges(db: Connection, symbol: str, start, end) -> list:
    """按日线修订时间和缺失交易日定位重算起点。保留原始历史作预热，防止成本分布断层。"""
    cursor = db.execute(
        """SELECT last_synced_at FROM collection_cursor
           WHERE dataset='筹码分布' AND market=%s AND symbol=%s""",
        (symbol[:2], symbol),
    ).fetchone()
    if not cursor:
        return [(start, end)]
    present = {
        row["business_date"]
        for row in db.facts(
            "chip_daily",
            "SELECT business_date,extra FROM chip_daily WHERE symbol=? AND business_date BETWEEN ? AND ?",
            (symbol, start, end),
            symbols={symbol},
            lo=start,
            hi=end,
        )
        if (row["extra"] or {}).get("algorithm") == VERSION
    }
    if not present:
        return [(start, end)]
    first = db.facts(
        "daily_bar",
        """SELECT min(day) AS day FROM daily_bar WHERE symbol=? AND adjust='none' AND day<=?
           AND (fetched_at>=? OR (day>=? AND turnover::DOUBLE>0 AND NOT (day=ANY(?))))""",
        (symbol, end, cursor["last_synced_at"], start, list(present)),
        symbols={symbol},
        hi=end,
    ).fetchone()["day"]
    # 开市日历补录和停牌修订也会改变有效日序列，即使日线本身没有更新。
    calendar = db.execute(
        """SELECT min(business_date) AS day FROM trade_calendar
        WHERE market=%s AND business_date<=%s AND updated_at>=%s""",
        (symbol[:2], end, cursor["last_synced_at"]),
    ).fetchone()["day"]
    status = db.facts(
        "security_status",
        """SELECT min(business_date) AS day FROM security_status
        WHERE symbol=? AND business_date<=? AND updated_at>=?""",
        (symbol, end, cursor["last_synced_at"]),
        symbols={symbol},
        hi=end,
    ).fetchone()["day"]
    changed = [d for d in (first, calendar, status) if d]
    return [(max(min(changed), start), end)] if changed else []

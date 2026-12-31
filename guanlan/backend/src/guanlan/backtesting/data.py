"""批量构造历史截面。时序输入只从过去递推，未来标签单独产生。"""

import numpy as np
import pandas as pd

from ..selection.store import MARKETS, Gap, calendar


def panel(db, end, rules, size):
    """逐日使用当时名录和交易状态。缺任一必需市场时拒绝完整实验。"""
    days = calendar(db, end, rules.include_bj, size)
    markets = sorted(MARKETS if rules.include_bj else {"SH", "SZ"})
    records = db.execute(
        """SELECT symbol,market,business_date,list_date,delist_date,name FROM security_master
        WHERE market=ANY(%s) AND business_date<=%s AND symbol ~ '^(SH[.]6|SZ[.][03]|BJ[.][489])[0-9]{5}$'
        ORDER BY business_date,updated_at,id""",
        (markets, end),
    ).fetchall()
    symbols = sorted({r["symbol"] for r in records})
    if {r["market"] for r in records if r["business_date"] <= days[0]} != set(markets):
        raise Gap(f"{days[0]} 缺少历史证券名录")
    if len(days) * len(symbols) > 9_000_000:
        raise Gap("范围超过本地内存预算，请缩短区间")
    idx = {s: i for i, s in enumerate(symbols)}
    dx = {d: i for i, d in enumerate(days)}
    shape = (len(days), len(symbols))
    listed = np.zeros(shape, bool)
    age = np.zeros(shape, np.int32)
    valid_name = listed.copy()
    import bisect
    import re

    for r in records:
        i = idx[r["symbol"]]
        start = bisect.bisect_left(days, r["business_date"])
        a = max(start, bisect.bisect_left(days, r["list_date"] or days[0]))
        b = (
            bisect.bisect_left(days, r["delist_date"])
            if r["delist_date"]
            else len(days)
        )
        listed[start:, i] = False
        if r["list_date"]:
            age[start:, i] = [(d - r["list_date"]).days for d in days[start:]]
        listed[a:b, i] = True
        valid_name[start:, i] = not re.search(
            r"^S?[*]?ST|^退市|退$", (r["name"] or "").strip().upper()
        )
    status = np.zeros(shape, np.int8)
    for r in db.stream_facts(
        "security_status",
        """SELECT symbol,business_date,suspended,risk_tag,
        extra->>'quote_name' AS quote FROM security_status WHERE business_date BETWEEN ? AND ?""",
        [days[0], days[-1]],
        lo=days[0],
        hi=days[-1],
    ):
        if r["symbol"] not in idx or r["business_date"] not in dx:
            continue
        cell = (dx[r["business_date"]], idx[r["symbol"]])
        tag = (r["risk_tag"] or "").strip().upper()
        if r["suspended"]:
            status[cell] = -1
        elif r["suspended"] is not None:
            if tag in ("1", "ST", "*ST", "SST", "S*ST") or re.match(
                r"^S?[*]?ST", (r["quote"] or "").upper()
            ):
                status[cell] = -2
            elif tag in ("0", "NORMAL", "正常") or r["quote"]:
                status[cell] = 1
    fields = ["open", "high", "low", "close", "volume", "amount", "turnover", "base"]
    raw = {k: np.full(shape, np.nan) for k in fields}
    for r in db.stream_facts(
        "daily_bar",
        """SELECT symbol,day,opening::double AS o,
        high::double AS h,low::double AS l,closing::double AS c,volume::double AS v,
        amount::double AS a,turnover::double AS t,
        coalesce(nullif(reference_price::double,0),nullif(previous_close::double,0),
        closing::double/nullif(1+change_pct::double,0))::double AS base
        FROM daily_bar WHERE day BETWEEN ? AND ? AND adjust='none'""",
        [days[0], days[-1]],
        lo=days[0],
        hi=days[-1],
    ):
        if r["symbol"] in idx and r["day"] in dx:
            cell = (dx[r["day"]], idx[r["symbol"]])
            for k, name in zip(
                fields, ("o", "h", "l", "c", "v", "a", "t", "base"), strict=True
            ):
                raw[k][cell] = r[name]

    def frame(v):
        return pd.DataFrame(v, index=days, columns=symbols)

    missing = listed & (
        (status == 0)
        | (
            (status == 1)
            & (
                ~np.isfinite(raw["close"])
                | ~np.isfinite(raw["volume"])
                | ~np.isfinite(raw["amount"])
            )
        )
    )
    if missing.any():
        i, j = np.argwhere(missing)[0]
        raise Gap(
            f"{days[i]} {symbols[j]} 等 {missing.sum()} 个股票日缺交易状态、量额或行情"
        )
    raw = {k: frame(v) for k, v in raw.items()}
    raw["age"] = frame(age)
    raw["listed"] = frame(listed)
    active = frame(listed & (status != -1))
    eligible = frame(listed & (status == 1) & valid_name)
    raw["close"] = raw["close"].where(active)
    prev = raw["close"].ffill().shift()
    ratios = raw["base"] / prev
    if (
        ((prev.notna() & raw["close"].notna()) & (~np.isfinite(ratios) | (ratios <= 0)))
        .any()
        .any()
    ):
        raise Gap("连续行情缺少可比价格，请检查昨收或涨跌幅")
    scale = ratios.where(prev.notna() & raw["close"].notna(), 1.0).cumprod()
    f = {k: raw[k].where(active) / scale for k in ("open", "high", "low", "close")}
    f["volume"] = raw["volume"].where(active)
    f["vwap"] = raw["amount"] / f["volume"].replace(0, np.nan) / scale
    raw["base_pool"] = eligible & (f["close"].rolling(21).count() == 21)
    eligible &= (raw["amount"].rolling(20).mean() >= rules.amount * 10000) & (
        f["close"].rolling(21).count() == 21
    )
    return f, raw, eligible


def target(fields, eligible, horizon=5):
    """T+1 开至 T+N 收，仅连续有效窗口。返回价格标签与同池等权超额标签。"""
    close = fields["close"]
    observed = (close.shift(-horizon) / fields["open"].shift(-1) - 1).where(
        eligible & (close.rolling(horizon).count().shift(-horizon) == horizon)
    )
    return observed, observed.sub(observed.mean(axis=1), axis=0)

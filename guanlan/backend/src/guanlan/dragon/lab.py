"""因子实验室。仅使用已结算标签。每日横截面等权，不把市场常数重复视为个股观测。"""

from math import isfinite

import numpy as np
import pandas as pd

from .factors import CATALOG, NAMES


def scalar(v):
    """统计量无定义时返回 JSON null。"""
    return round(float(v), 6) if v is not None and isfinite(v) else None


def _corr(x, y):
    """按列配对去缺失，常量列没有相关性。"""
    valid = np.isfinite(x) & np.isfinite(y)
    n = valid.sum(axis=0)
    a, b = np.where(valid, x, 0.0), np.where(valid, y, 0.0)
    a = np.where(valid, a - a.sum(axis=0) / np.maximum(1, n), 0.0)
    b = np.where(valid, b - b.sum(axis=0) / np.maximum(1, n), 0.0)
    denom = np.sqrt((a * a).sum(axis=0) * (b * b).sum(axis=0))
    return np.divide(
        (a * b).sum(axis=0),
        denom,
        out=np.full(len(n), np.nan),
        where=(denom > 1e-12) & (n >= 5),
    )


def diagnostics(rows: list) -> tuple:
    """日截面至少五个有效配对，以平均秩处理并列。市场因子改按非重复日期计算。"""
    x = np.array([r["features"] for r in rows], dtype=float)
    y = np.array([r["profit"] for r in rows], dtype=float)[:, None]
    frame = pd.DataFrame(x)
    dates = np.array([r["day"] for r in rows])
    grouped = frame.groupby(dates, sort=True)
    ranks = grouped.rank()
    returns = pd.DataFrame(np.where(np.isfinite(x), y, np.nan)).groupby(dates).rank()
    counts = grouped.transform("count")
    fractions = (ranks - 0.5) / counts.where(counts >= 5)
    ic = []
    ric = []
    for idx in grouped.indices.values():
        ic.append(_corr(x[idx], y[idx]))
        ric.append(_corr(ranks.values[idx], returns.values[idx]))
    # 日内无截面差异的情绪指标，按日均结果计算时间序列 IC。
    market = [i for i, c in enumerate(CATALOG) if c["group"] == "F"]
    mx = grouped.first().iloc[:, market]
    my = pd.DataFrame(y).groupby(dates).mean().values

    def series_stats(a, b):
        ranks = a.rank()
        target = pd.DataFrame(np.where(a.notna(), b, np.nan)).rank()
        return _corr(a.values, b), _corr(ranks.values, target.values)

    times = series_stats(mx, my)

    groups = []
    for q in range(5):
        daily = (
            pd.DataFrame(
                np.where((fractions >= q / 5) & (fractions < (q + 1) / 5), y, np.nan)
            )
            .groupby(dates)
            .mean()
        )
        groups.append(daily.mean())
    ic, ric = pd.DataFrame(ic), pd.DataFrame(ric)
    info = []
    for j, c in enumerate(CATALOG):
        seq = ric[j].dropna()
        n = len(seq)
        avg = scalar(ic[j].mean())
        rank = scalar(seq.mean())
        std = scalar(seq.std())
        ratio = scalar(rank / std) if rank is not None and std else None
        before = scalar(seq.iloc[:-20].mean()) if n >= 40 else None
        last = scalar(seq.tail(20).mean()) if n >= 20 else None
        bins = [scalar(group[j]) for group in groups]
        if j in market:
            col = market.index(j)
            n = int(mx.iloc[:, col].count())
            avg, rank = [scalar(v[col]) for v in times]
            ratio = None
            valid_days = mx.iloc[:, col].notna()
            observed = mx.iloc[:, [col]][valid_days]
            target = my[valid_days]
            last = (
                scalar(series_stats(observed.tail(20), target[-20:])[1][0])
                if n >= 20
                else None
            )
            before = (
                scalar(series_stats(observed.iloc[:-20], target[:-20])[1][0])
                if n >= 40
                else None
            )
            z = mx.iloc[:, col]
            pct = (z.rank() - 0.5) / max(n, 1)
            bins = [
                scalar(my[(pct >= q / 5) & (pct < (q + 1) / 5)].mean())
                if ((pct >= q / 5) & (pct < (q + 1) / 5)).any() and n >= 5
                else None
                for q in range(5)
            ]
        valid = int(frame[j].count())
        state = "正常"
        if valid < len(rows) * 0.3:
            state = "覆盖不足"
        elif frame[j].nunique() < 2:
            state = "常量"
        elif before is None or last is None:
            state = "窗口不足"
        elif abs(before) >= 0.05 and before * last < 0:
            state = "方向反转"
        elif abs(before) >= 0.05 and abs(last) < abs(before) * 0.4:
            state = "衰减"
        trend = None
        if None not in bins:
            trend = (
                "递增"
                if bins == sorted(bins)
                else "递减"
                if bins == sorted(bins, reverse=True)
                else "非单调"
            )
        info.append(
            {
                **c,
                "method": "时间序列" if j in market else "日截面",
                "n": valid,
                "days": n,
                "coverage": scalar(valid / len(rows)),
                "ic": avg,
                "rank": rank,
                "icir": ratio,
                "prior": before,
                "recent": last,
                "state": state,
                "trend": trend,
                "bins": bins,
                "spread": scalar(bins[-1] - bins[0]) if None not in bins else None,
            }
        )
    return info, frame


def analyze(rows: list, model: dict) -> dict:
    """关联训练期实际使用列和贡献。相关性只对有至少 20 组共同观测的列报告。"""
    if not rows:
        return {
            "size": 0,
            "factors": [{**c, "state": "无结算"} for c in CATALOG],
            "pairs": [],
        }
    info, frame = diagnostics(rows)
    for item in info:
        name = item["name"]
        item["training"] = model.get("training", {}).get(name)
        item["used"] = name in model.get("columns", [])
        item["importance"] = model.get("importance", {}).get(name)
    corr = frame.corr(min_periods=20).values
    pairs = [
        {"left": NAMES[i], "right": NAMES[j], "corr": scalar(corr[i, j])}
        for i, j in zip(*np.where(np.triu(abs(corr) >= 0.8, 1)), strict=True)
    ]
    return {
        "size": len(rows),
        "factors": info,
        "pairs": sorted(pairs, key=lambda r: -abs(r["corr"])),
    }

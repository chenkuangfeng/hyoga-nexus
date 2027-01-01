"""模型中心样本外报告。标签诊断和可交易组合分开，排名时不读取未来收益。"""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..backtesting.portfolio import number


def _mean(values):
    return number(np.mean(values)) if len(values) else None


def _ratio(series):
    sd = series.std()
    return number(series.mean() / sd) if sd > 0 else None


@dataclass
class _Basket:
    """逐日累加已结算的证券日，避免在每个分层重复持有全部行情。"""

    selected: int = 0
    count: int = 0
    wins: int = 0
    losses: int = 0
    gains: float = 0
    loss: float = 0
    excess: float = 0

    def add(self, values, relative):
        valid = np.isfinite(values)
        r = values[valid]
        self.selected += len(values)
        self.count += len(r)
        self.wins += int((r > 0).sum())
        self.losses += int((r < 0).sum())
        self.gains += float(r[r > 0].sum())
        self.loss -= float(r[r < 0].sum())
        self.excess += float(relative[valid].sum())
        return _mean(r)

    def summary(self):
        return {
            "selected": self.selected,
            "count": self.count,
            "avg": (self.gains - self.loss) / self.count if self.count else None,
            "excess": number(self.excess / self.count) if self.count else None,
            "win": self.wins / self.count if self.count else None,
            "payoff": self.gains * self.losses / (self.loss * self.wins)
            if self.wins and self.loss
            else None,
        }


def _baskets(scores, raw, excess):
    """同分按证券代码排序。不足 K 只或不足分层数的当天不参与对应统计。"""
    baskets = {f"Top {k}": _Basket() for k in (5, 10, 20, 50)}
    spreads = defaultdict(list)
    turnover = defaultdict(list)
    previous = {}
    daily = {}
    for day, row in scores.dropna(how="all").iterrows():
        ordered = row.dropna().sort_index().sort_values(ascending=False, kind="stable")
        daily[day] = ordered.to_dict()
        returns = raw.loc[day, ordered.index].to_numpy()
        relative = excess.loc[day, ordered.index].to_numpy()

        def collect(key, ids, returns=returns, relative=relative):
            return baskets.setdefault(key, _Basket()).add(returns[ids], relative[ids])

        positions = np.arange(len(ordered))
        for k in (5, 10, 20, 50):
            key = f"Top {k}"
            if len(ordered) < k:
                previous.pop(key, None)
                continue
            collect(key, positions[:k])
            members = set(ordered.index[:k])
            if key in previous:
                turnover[key].append(len(members - previous[key]) / k)
            previous[key] = members
        for n in (5, 10):
            if len(ordered) >= n:
                means = [
                    collect(f"{n} 层 · Q{n - i}", ids)
                    for i, ids in enumerate(np.array_split(positions, n))
                ]
                if means[0] is not None and means[-1] is not None:
                    spreads[n].append(means[0] - means[-1])
    return (
        daily,
        [
            {"key": k, **v.summary(), "turnover": _mean(turnover[k])}
            for k, v in baskets.items()
        ],
        [_mean(spreads[n]) for n in (5, 10)],
    )


def _probability(pred, actual):
    """二分类 AUC 使用平均秩处理并列，单类不报告 AUC。"""
    positive = actual > 0
    n = int(positive.sum())
    pairs = n * (len(pred) - n)
    bins = []
    for i in range(10):
        mask = np.minimum((pred * 10).astype(int), 9) == i
        if mask.any():
            bins.append(
                {
                    "key": f"{i * 10}–{(i + 1) * 10}%",
                    "count": int(mask.sum()),
                    "predicted": _mean(pred[mask]),
                    "observed": _mean(actual[mask]),
                }
            )
    return {
        "auc": number(
            (pd.Series(pred).rank()[positive].sum() - n * (n + 1) / 2) / pairs
        )
        if pairs
        else None,
        "brier": _mean((pred - actual) ** 2),
        "calibration": bins,
    }


def diagnose(
    scores, labels, raw, excess, ages, horizon, classification, *, kind="up", top_k=10
):
    """返回展示摘要和未过滤退出日的逐日信号，年龄从每折首次预测日起算。"""
    valid = scores.notna() & labels.notna()
    pred, actual = scores.to_numpy()[valid], labels.to_numpy()[valid]
    common = valid & (valid.sum(axis=1) >= 3).to_numpy()[:, None]
    # 保持已有启用口径，上涨概率的排序对照实际收益，误差和校准对照方向。
    a, b = (
        scores.where(common),
        (raw if kind == "up" and classification else labels).where(common),
    )
    ic = a.corrwith(b, axis=1).dropna()
    rank = a.rank(axis=1).corrwith(b.rank(axis=1), axis=1).dropna()
    daily, baskets, spreads = _baskets(scores, raw, excess)
    ranking = {}
    if kind in {"topk", "percentile"}:
        k = top_k if kind == "topk" else 10
        hits = []
        for day, ordered in daily.items():
            if len(ordered) <= k or raw.loc[day].count() <= k:
                continue
            actual_top = raw.loc[day].dropna().sort_index().nlargest(k).index
            picked = list(ordered)[:k]
            if raw.loc[day, picked].notna().all():
                hits.append(len(set(picked).intersection(actual_top)) / k)
        ranking = {"hit_rate": _mean(hits), "hit_k": k, "hit_days": len(hits)}
    rolling = rank.rolling(20).mean()
    periods = []
    for month, group in scores.dropna(how="all").groupby(lambda d: str(d)[:7]):
        ranks = rank.reindex(group.index).dropna()
        periods.append(
            {
                "key": month,
                "rolling": number(rolling.get(ranks.index[-1])) if len(ranks) else None,
                "days": len(ranks),
                "ic": number(ic.reindex(group.index).mean()),
                "rank": number(ranks.mean()),
                "positive": _mean(ranks > 0),
            }
        )
    decay = []
    for lo, hi in ((1, 5), (6, 10), (11, 20), (21, 40), (41, 1260)):
        mask = valid.to_numpy() & (ages >= lo) & (ages <= hi)
        if mask.any():
            rows = mask.any(axis=1)
            x, y = a.loc[rows].where(mask[rows]), b.loc[rows].where(mask[rows])
            corr = (
                x.rank(axis=1)
                .corrwith(y.rank(axis=1), axis=1)
                .where(mask[rows].sum(axis=1) >= 3)
                .dropna()
            )
            decay.append(
                {
                    "key": f"{lo}–{hi}" if lo < 41 else "41+",
                    "days": len(corr),
                    "rank": number(corr.mean()),
                    "count": int(mask.sum()),
                    "mae": _mean(
                        abs(scores.to_numpy()[mask] - labels.to_numpy()[mask])
                    ),
                }
            )
    monotonic = []
    for n in (5, 10):
        means = [row["avg"] for row in baskets if row["key"].startswith(f"{n} 层")]
        monotonic.append(
            _mean(np.diff(means) < 0) if len(means) == n and None not in means else None
        )
    return dict(
        monotonic=monotonic,
        horizon=horizon,
        start=str(min(daily)),
        end=str(max(daily)),
        count=len(pred),
        days=len(rank),
        ic=number(ic.mean()),
        icir=_ratio(ic),
        rank_ic=number(rank.mean()),
        rank_icir=_ratio(rank),
        positive=_mean(rank > 0),
        rmse=number(np.sqrt(_mean((pred - actual) ** 2))),
        periods=periods,
        decay=decay,
        baskets=baskets,
        spreads=spreads,
        **ranking,
        **(_probability(pred, actual) if classification else {}),
    ), daily

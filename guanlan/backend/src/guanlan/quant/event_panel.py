"""按可结算的龙虎榜股票日对齐通用因子和事件特征，共用量化队列。"""

import numpy as np
import pandas as pd

from ..backtesting.portfolio import number
from ..dragon.data import load
from ..dragon.factors import CATALOG
from ..dragon.study import walk
from ..review.source import Source
from ..selection.store import Gap
from .factors import compute


def report(db, inputs, req, frozen=None):
    """等权合成日内平均秩。保留原事件 T+2 标签，市场级特征不进入截面。"""
    event = req.event_factor or req.factor
    if inputs is not None:
        fields, _, eligible = inputs
        common = compute(req.factor, fields).where(eligible)
    source = Source(db, req.event_market, req.end)
    events, bars, pools, themes, finance, _, _, context, *_ = load(source)
    train, *_ = walk(source.days, events, bars, pools, themes, finance, context)
    days = set(common.index if inputs is not None else source.days[-req.days :])
    ix = next(i for i, r in enumerate(CATALOG) if "dragon." + r["id"] == event)
    rows = [
        (r["day"], r["symbol"], r["features"][ix], r["profit"] / 100)
        for r in train
        if r["day"] in days and r["eligible"]
    ]
    frame = pd.DataFrame(rows, columns=["day", "symbol", "event", "target"])
    if inputs is None:
        from .batch import base_pool
        from .configuration import Pool

        scope = Pool(**frozen) if frozen else req.pool
        if scope and not frame.empty and (scope.scope != "all" or scope.age):
            # 事件样本本身已有交易资格。只在额外要求上市天数时读取日线面板。
            selected = pd.DataFrame(
                True,
                index=sorted(frame.day.unique()),
                columns=sorted(frame.symbol.unique()),
            )
            raw = {}
            if scope.age:
                from ..backtesting.data import panel

                raw["age"] = panel(db, req.end, req.rules, req.days)[1][
                    "age"
                ].reindex_like(selected)
            selected = base_pool(db, ({}, raw, selected), scope)
            frame = frame.loc[[selected.at[d, s] for d, s, _, _ in rows]]
        return evaluate(frame, None, event)
    frame["common"] = [common.at[d, s] if s in common else None for d, s, _, _ in rows]
    return evaluate(frame, req.factor, req.event_factor)


def evaluate(frame, common, event):
    """同一批有效观测对照单因子与组合，不足五只的交易日剔除。"""
    valid = frame.dropna().copy()
    valid = valid[valid.groupby("day").symbol.transform("size") >= 5].copy()
    if valid.empty:
        raise Gap("事件检验需要同日不少于五个已结算且因子齐全的上榜样本")
    if common:
        ranks = valid.groupby("day")[["common", "event"]].rank(pct=True)
        valid["combined"] = ranks.mean(axis=1)
    else:
        valid["combined"] = valid["event"]
    grouped = valid.groupby("day")

    def daily(column, rank=True):
        return pd.Series(
            [
                g[column].rank().corr(g.target.rank())
                if rank
                else g[column].corr(g.target)
                for _, g in grouped
            ],
            dtype=float,
        )

    ic = daily("combined")
    if not ic.count():
        raise Gap("因子没有有效的日截面变异")
    group = np.ceil(grouped.combined.rank(pct=True) * 5)
    layers = valid.groupby(["day", group]).target.mean().groupby(level=1).mean()
    return {
        "factor": common or event,
        "event": event,
        "days": int(ic.count()),
        "coverage": len(valid) / len(frame),
        "ic": number(daily("combined", False).mean()),
        "rank_ic": number(ic.mean()),
        "icir": number(ic.mean() / ic.std()) if ic.std() > 0 else None,
        "single": [number(daily(k).mean()) for k in ("common", "event")]
        if common
        else None,
        "layers": [number(layers.get(i)) for i in range(1, 6)],
        "periods": [
            number(x.mean()) for x in np.array_split(ic.to_numpy(), 3) if len(x)
        ],
    }

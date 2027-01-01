"""观澜预测标签。输入为时点股票池和可比价格，行索引始终为信号日。"""

import numpy as np
import pandas as pd

from ..backtesting.data import target

BINARY = {"up", "threshold", "outperform", "topk"}
MULTI = {"barrier", "direction"}
CLASSIFIERS = BINARY | MULTI
RISK = {"adverse", "volatility"}
NAMES = {
    "return": "绝对收益率",
    "excess": "同池等权超额收益",
    "up": "上涨概率",
    "threshold": "收益达标概率",
    "peak": "区间最高收益率",
    "adverse": "区间最大浮亏",
    "percentile": "收益率百分位",
    "outperform": "跑赢同池概率",
    "barrier": "三重障碍",
    "volatility": "未来波动率",
    "direction": "涨跌三分类",
    "topk": "前 K 名概率",
    "industry_excess": "行业超额收益",
}
PARAMS = {
    "threshold": ("threshold_pct",),
    "topk": ("top_k",),
    "direction": ("neutral_pct",),
    "barrier": ("profit_pct", "loss_pct", "scale_barriers"),
}


def options(spec):
    """仅冻结影响当前目标的参数，旧版无参订阅契约不变。"""
    return {name: getattr(spec, name) for name in PARAMS.get(spec.target, ())}


def _barriers(fields, entry, spec):
    """A 股买入日不可卖。先看次日开盘跳空，再看日内区间，双触发取止损。"""
    scale = 1
    if spec.scale_barriers:
        scale = (
            fields["close"].pct_change(fill_method=None).rolling(20).std() / 0.02
        ).clip(0.5, 2)
    # 复权价格浮点误差不应把恰好触线判为未触线。
    upper = entry * (1 + spec.profit_pct * scale / 100) - entry * 1e-12
    lower = entry * (1 - spec.loss_pct * scale / 100) + entry * 1e-12
    result = pd.DataFrame(0.0, index=entry.index, columns=entry.columns)
    valid = upper.notna() & lower.notna()
    for step in range(2, spec.horizon + 1):
        opening, high, low = (fields[k].shift(-step) for k in ("open", "high", "low"))
        pending = result.eq(0)
        valid &= ~pending | (
            (opening > 0) & (high >= opening) & (low > 0) & (low <= opening)
        )
        stop = low <= lower
        win = (opening >= upper) | (~stop & (high >= upper))
        result = result.mask(pending & stop, -1.0).mask(pending & win, 1.0)
    return result.where(valid)


def _industry(db, raw):
    """计算观测日池内同行等权基准，缺行业或不足两只不生成标签。"""
    from .ranking import industries

    mapping = industries(db, raw.index)
    output = []
    for day, row in raw.iterrows():
        groups = row.groupby([mapping[day].get(s[3:], np.nan) for s in raw.columns])
        output.append(
            (row - groups.transform("mean")).where(groups.transform("count") >= 2)
        )
    return pd.DataFrame(output, index=raw.index, columns=raw.columns)


def outcomes(db, fields, base, spec):
    """返回到期收益、同池超额和学习标签。三分类为 -1/0/1，风险统一为越高越安全。"""
    n = spec.horizon
    raw, excess = target(fields, base, n)
    entry = fields["open"].shift(-1)
    valid = raw.notna() & (entry > 0) & np.isfinite(raw)
    kind = spec.target
    if kind == "return":
        label = raw
    elif kind == "excess":
        label = excess
    elif kind == "industry_excess":
        label = _industry(db, raw)
    elif kind == "up":
        label = (raw > 0).astype(float)
    elif kind == "threshold":
        label = (raw.round(12) > spec.threshold_pct / 100).astype(float)
    elif kind == "outperform":
        label = (excess > 0).astype(float).where(raw.count(axis=1) > 1, axis=0)
    elif kind in ("topk", "percentile"):
        if kind == "topk":
            rank = (
                raw.sort_index(axis=1)
                .rank(axis=1, ascending=False, method="first")
                .reindex(columns=raw.columns)
            )
            label = (
                (rank <= spec.top_k)
                .astype(float)
                .where(raw.count(axis=1) > spec.top_k, axis=0)
            )
        else:
            label = raw.rank(axis=1, pct=True).where(raw.count(axis=1) > 1, axis=0)
    elif kind == "direction":
        end = raw.round(12)
        width = spec.neutral_pct / 100
        label = (end > width).astype(float) - (end < -width).astype(float)
    elif kind == "barrier":
        label = _barriers(fields, entry, spec)
    elif kind == "volatility":
        # 首日只包含买入后收益，其余日使用相邻收盘收益。负值使低波动排前。
        close = fields["close"]
        first = close.shift(-1) / entry - 1
        changes = close.pct_change(fill_method=None)
        total = first + changes.rolling(n - 1).sum().shift(-n)
        squares = first**2 + (changes**2).rolling(n - 1).sum().shift(-n)
        label = -np.sqrt(((squares - total**2 / n) / (n - 1)).clip(lower=0))
    elif kind == "peak":
        highs = fields["high"].where(fields["high"] >= fields["open"])
        label = highs.rolling(n).max().shift(-n) / entry - 1
    elif kind == "adverse":
        lows = fields["low"].where(fields["low"] > 0)
        label = (lows.rolling(n).min().shift(-n) / entry - 1).clip(upper=0)
    else:
        raise ValueError("未知预测目标")
    return raw, excess, label.where(valid & np.isfinite(label))

"""固定交易规则下的模型对照，独立于用户策略与启用状态。"""

import hashlib

import numpy as np

from ..backtesting.dropout import backtest
from ..backtesting.portfolio import number
from ..selection.store import Gap
from .configuration import Experiment
from .targets import options


def _annual(nav, days):
    with np.errstate(over="ignore"):
        return number(np.power(nav, 252 / days) - 1) if days >= 2 else None


def evaluate_portfolio(db, inputs, base, daily, ages, spec):
    """冻结预测覆盖、交易价格和限价，避免跨版本误比。无成交时仅报告原因。"""
    fields, raw, _ = inputs
    rules = Experiment(
        kind="portfolio", cost=10, close_cost=10, n_drop=2, account=1000000
    )
    digest = hashlib.sha256(
        str(
            ("v1", spec.target, spec.horizon, spec.segments, spec.folds, spec.train_pct)
        ).encode()
    )
    if options(spec):
        digest.update(str(options(spec)).encode())
    for array in (ages, fields["close"], fields["open"], raw["open"]):
        digest.update(np.ascontiguousarray(array))
    try:
        result = backtest(db, inputs, daily, rules, 10, digest=digest)
    except Gap as exc:
        return {"reason": str(exc)}, digest.hexdigest()
    identity = digest.hexdigest()
    if not result["filled"]:
        return {
            "reason": "没有买入成交，请检查交易状态、开盘价和涨跌停覆盖。",
            "blocked": result["blocked"],
        }, identity
    # 同池等权基准首日从开盘起算，随后按前一收盘时可见的股票池每日再平衡。
    first = base.index.get_loc(min(daily)) + 1
    curve = result["curve"]
    days = len(curve)
    close = fields["close"].iloc[first : first + days]
    prior = fields["close"].iloc[first - 1 : first + days - 1].to_numpy(copy=True)
    prior[0] = fields["open"].iloc[first]
    eligible = base.iloc[first - 1 : first + days - 1].to_numpy()
    change = (close / prior - 1).where(eligible).mean(axis=1)
    benchmark = number((1 + change).prod() - 1) if change.notna().all() else None
    annual = _annual(curve[-1]["nav"], days)
    reference = _annual(1 + benchmark, days) if benchmark is not None else None
    duration = longest = 0
    for row in curve:
        duration = duration + 1 if row["drawdown"] < 0 else 0
        longest = max(duration, longest)
    trades = result.pop("trades")
    result.pop("grid")
    result.update(
        gross=result["net"] + result["fees"] / rules.account,
        annual=annual,
        benchmark=benchmark,
        longest=longest,
        annual_excess=annual - reference
        if annual is not None and reference is not None
        else None,
        calmar=number(annual / result["drawdown"])
        if annual is not None and result["drawdown"]
        else None,
        turnover=sum(t[3] for t in trades)
        / (2 * rules.account * sum(r["nav"] for r in curve)),
        blocked_rate=result["blocked"] / (result["blocked"] + len(trades)),
    )
    return result, identity

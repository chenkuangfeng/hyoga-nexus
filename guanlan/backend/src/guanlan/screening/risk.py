"""从本地 A 股收盘价估算每日等权组合风险，结果仅用于样本描述。"""

from collections import Counter
from datetime import date, datetime

import numpy as np
from fastapi import HTTPException
from pydantic import BaseModel, Field

from ..market.windows import ZONE
from ..watchlist import SymbolStr
from .engine import _load, board_members
from .optimization import Limits, compare


class Basket(BaseModel, extra="forbid"):
    """限制相关矩阵大小和回看深度，不接受外部价格。"""

    symbols: list[SymbolStr] = Field(min_length=2, max_length=20)
    as_of: date
    window: int = Field(default=120, ge=20, le=250)
    limits: Limits | None = None


def metrics(prices, *, limits=None, symbols=None, sectors=None):
    """按时间升序处理日期×证券矩阵。缺口两侧剔除，至少 20 个共同收益。"""
    p = np.asarray(prices, dtype=float)
    valid = (np.isfinite(p) & (p > 0)).all(axis=1)
    pairs = valid[1:] & valid[:-1]
    returns = p[1:][pairs] / p[:-1][pairs] - 1
    out = {"samples": len(returns), "intervals": len(pairs)}
    if len(returns) < 20:
        return out
    if limits:
        out["comparison"] = compare(returns, symbols, sectors, limits)
    daily = returns.mean(axis=1)
    loss = -daily
    threshold = np.quantile(loss, 0.95)
    # 将初始净值计入峰值，防止首日亏损被忽略。
    nav = np.r_[1.0, np.cumprod(1 + daily)]
    cov = np.cov(returns.T)
    sigma = np.sqrt(np.diag(cov))
    scale = np.outer(sigma, sigma)
    variance = daily.var(ddof=1)
    return dict(
        out,
        var=float(threshold),
        cvar=float(loss[loss >= threshold].mean()),
        drawdown=float(1 - (nav / np.maximum.accumulate(nav)).min())
        if pairs.all()
        else None,
        volatility=float(np.sqrt(variance)),
        contributions=(cov.mean(axis=1) / len(sigma) / variance).tolist()
        if variance > 1e-24
        else None,
        correlations=[
            [
                float(np.clip(c / s, -1, 1))
                if s > 0 and sigma[i] > 1e-12 and sigma[j] > 1e-12
                else None
                for j, (c, s) in enumerate(zip(row, scale[i]))
            ]
            for i, row in enumerate(cov)
        ],
    )


def analyze(db, body: Basket):
    """使用名录市场日期并集，按截止日行业归属分摊等权敞口。"""
    symbols = body.symbols
    listed = [
        r["symbol"]
        for r in db.execute(
            "SELECT symbol FROM a_share WHERE market=ANY(%s)",
            (list({s.split(".")[0] for s in symbols}),),
        )
    ]
    if len(set(symbols)) != len(symbols) or not set(symbols).issubset(listed):
        raise HTTPException(422, "invalid_basket")
    end = min(body.as_of, datetime.now(ZONE).date())
    days = [
        r["day"]
        for r in db.facts(
            "daily_bar",
            """SELECT DISTINCT day FROM daily_bar
        WHERE symbol=ANY(?) AND day<=? AND adjust='none' ORDER BY day DESC LIMIT ?""",
            (listed, end, body.window + 1),
            symbols=listed,
            hi=end,
        )
    ]
    if not days:
        return {"samples": 0, "intervals": 0}
    prices = [
        values[::-1] for _, _, values, _ in _load(db, "日线", ["close"], symbols, days)
    ]
    boards = board_members(db, days[0])
    sectors = []
    for symbol in symbols:
        labels = [
            k.split(" · ", 1)[1]
            for k, v in boards.items()
            if k.startswith("行业成员 · ") and symbol in v
        ]
        sectors.append(
            labels[0] if len(labels) == 1 else "多行业" if labels else "未知"
        )
    return dict(
        metrics(
            np.array(prices).T, limits=body.limits, symbols=symbols, sectors=sectors
        ),
        start=days[-1],
        end=days[0],
        sectors=Counter(sectors),
    )

"""盘后双策略实验。所有百分比输入均用小数，展示得分与收益分离。"""

from collections import Counter
from math import isfinite
from statistics import fmean

from pydantic import BaseModel, Field, model_validator


class Rules(BaseModel, extra="forbid"):
    """设置更改只影响下一次生成，关闭调度不影响历史结算。"""

    include_bj: bool = True
    automatic: bool = False
    breakout: bool = True
    pullback: bool = True
    amount: int = Field(10000, ge=0, le=10000000)
    volume_ratio: float = Field(2, ge=1, le=20)
    shrink: float = Field(0.8, gt=0, le=1)
    limit: int = Field(10, ge=1, le=50)
    per_sector: int = Field(2, ge=1, le=50)

    @model_validator(mode="after")
    def enabled(self):
        """至少保留一条路径。"""
        if not self.breakout and not self.pullback:
            raise ValueError("未选择策略")
        return self


def reference(bar):
    """按除权参考价、来源昨收、来源涨跌幅反推的顺序确定可比基准。"""
    for field in ("reference_price", "previous_close"):
        if bar.get(field) and bar[field] > 0:
            return bar[field]
    change = bar.get("change_pct")
    if change is not None and change > -1:
        return bar["closing"] / (1 + change)
    return None


def adjusted(rows):
    """从末日向前链接连续交易日，返回同一价格尺度的收盘、最高与开盘。"""
    scale = 1.0
    result = []
    for i in range(len(rows) - 1, -1, -1):
        bar = rows[i]
        values = tuple(bar[k] * scale for k in ("closing", "high", "opening"))
        if not all(isfinite(v) and v > 0 for v in values):
            return None
        result.append(values)
        if i:
            base = reference(bar)
            if not base:
                return None
            scale *= base / rows[i - 1]["closing"]
    return result[::-1]


def evaluate(rows, rules):
    """输入连续 21 个交易日。突破基准及均量都不含当日，返回首个排除原因。"""
    today = rows[-1]
    if any(r.get("amount") is None or not r.get("volume") for r in rows):
        return "缺量额", {}
    amount = fmean(r["amount"] for r in rows[-20:])
    if amount < rules.amount * 10000:
        return "流动性", {}
    values = adjusted(rows)
    if not values:
        return "缺可比价格", {}
    close = [r[0] for r in values]
    price = close[-1]
    ma = fmean(close[-20:])
    prev = fmean(close[:-1])
    high = max(r[1] for r in values[:-1])
    ratio = today["volume"] / fmean(r["volume"] for r in rows[-6:-1])
    change = price / close[-2] - 1
    turn = today["turnover"]
    if rules.breakout and turn is None:
        return "缺换手率", {}
    return score(rules, price, ma, prev, high, ratio, change, turn, amount)


def score(rules, price, ma, prev, high, ratio, change, turn, amount):
    """日常与历史实验共用同一判定，避免策略在回放时漂移。"""
    distance = price / ma - 1
    scores = {}
    if (
        rules.breakout
        and ratio >= rules.volume_ratio
        and turn >= 0.03
        and 0.02 <= change <= 0.099
        and price >= high * 0.99
        and distance > 0
    ):
        scores["放量突破"] = round(
            40 * min(1, ratio / 3)
            + 35 * min(1, change / 0.07)
            + 25 * min(1, turn / 0.06),
            4,
        )
    if (
        rules.pullback
        and ma > prev
        and change < 0
        and abs(distance) <= 0.03
        and ratio <= rules.shrink
    ):
        scores["缩量回调"] = round(
            40 * (1 - abs(distance) / 0.03)
            + 35 * (1 - ratio)
            + 25 * min(1, (ma / prev - 1) / 0.01),
            4,
        )
    risk = (
        "量比异常"
        if ratio >= 9
        else "高换手"
        if (turn or 0) >= 0.24
        else "涨幅过高"
        if change >= 0.098
        else ""
    )
    return ("命中" if scores else "未命中"), {
        "scores": scores,
        "amount": amount,
        "ratio": ratio,
        "distance": distance,
        "change": change,
        "turnover": turn,
        "high": high,
        "price": price,
        "ma": ma,
        "risk": risk,
    }


def rank(hits, rules):
    """各策略独立取前 50，去重后执行风险与行业硬上限。"""
    for strategy in ("放量突破", "缩量回调"):
        ordered = sorted(
            (r for r in hits if strategy in r["scores"]),
            key=lambda r: (-r["scores"][strategy], -r["amount"], r["symbol"]),
        )
        for i, r in enumerate(ordered, 1):
            r.setdefault("ranks", {})[strategy] = i
    pool = sorted(
        (r for r in hits if min(r["ranks"].values()) <= 50),
        key=lambda r: (min(r["ranks"].values()), -r["amount"], r["symbol"]),
    )
    return diversify(pool, rules)


def diversify(pool, rules):
    """所有排名实验共用行业和风险限制。"""
    sectors = Counter()
    selected = 0
    for r in pool:
        sector = r["sector"]
        reason = r["risk"]
        if not reason and sectors[sector] >= rules.per_sector:
            reason = "行业上限"
        if not reason and selected >= rules.limit:
            reason = "名额已满"
        if not reason:
            sectors[sector] += 1
            selected += 1
        r["excluded"] = reason
    return pool

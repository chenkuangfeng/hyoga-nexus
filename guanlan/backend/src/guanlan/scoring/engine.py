"""单股有序状态机，价格、成交量和同版本成绩分别保存有界窗口。"""

from math import isfinite

from ..collection.indicators import advance
from .config import NAMES, Params, Rules
from .model import evaluate, statistics


def empty(reason: str) -> dict:
    """未评分与真实零分不同，所有数值和评级为 null。"""
    return dict.fromkeys(
        [
            *(n + "Score" for n in NAMES),
            "totalScore",
            "baseScore",
            "riskScore",
            "grade",
            "gradeName",
        ]
    ) | {"status": reason, "scoreDetails": [], "riskDetails": []}


def step(
    state: dict,
    bar: dict,
    rules: Rules,
    *,
    standard: Params | None = None,
    output: dict | None = None,
) -> dict:
    """按单个交易日推进。停牌不推进，缺口重新预热。可选 output 接收标准口径指标。"""
    rows = state.setdefault("rows", [])
    scores = state.setdefault("scores", [])
    if bar.get("suspended") or bar.get("volume") == 0:
        return empty("suspended") | statistics([], rules)
    required = ("opening", "high", "low", "closing", "volume")
    if (
        bar.get("adjust", "none") != "none"
        or any(
            bar.get(k) is None or not isfinite(bar[k]) or bar[k] <= 0 for k in required
        )
        or not bar["low"]
        <= min(bar["opening"], bar["closing"])
        <= max(bar["opening"], bar["closing"])
        <= bar["high"]
    ):
        state.clear()
        return empty("missing") | statistics([], rules)
    current = {k: bar[k] for k in required}
    current["day"] = str(bar["day"])
    rows.append(current)
    values = advance(state.setdefault("indicators", {}), rows, rules)
    if output is not None:
        # 默认规则只递推一次。自定义周期绝不能改变无版本的技术指标表。
        common = state["indicators"]
        fixed = values
        if standard is not None:
            common = state.setdefault("standard", {})
            fixed = advance(common, rows, standard)
        output.update({k: v for k, v in fixed.items() if k not in ("ma60", "rsi")})
        if "rsi" in fixed and common["gain"] + common["loss"]:
            output["rsi14"] = fixed["rsi"]
    current.update(values)
    needed = rules.warmup
    if len(rows) < needed:
        result = empty("insufficient")
    else:
        result = evaluate(rows, rules) | {"status": "ok"}
    result.update(validDays=state["indicators"]["count"], requiredDays=needed)
    scores.append(result["totalScore"])
    del scores[:-20]
    del rows[: -max(needed, 20)]
    return result | statistics(scores, rules)

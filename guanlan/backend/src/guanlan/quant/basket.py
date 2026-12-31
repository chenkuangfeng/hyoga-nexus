"""对已完成的通用因子检验按方向等权组合。固定截面后再取自选或候选股。"""

from ..selection.engine import Rules
from ..selection.store import Gap
from .data import panel
from .factors import compute


def approved(db, ids, day, bj):
    """要求验证结束早于评分日，三个时段方向一致，禁止混入事件特征。"""
    factors = {}
    for row in db.execute(
        """SELECT id,request,result FROM quant_experiment
      WHERE id=ANY(%s) AND state='done' AND request->'params'->>'kind'='factor' AND request->'params'->>'event_factor' IS NULL""",
        (ids,),
    ):
        req, result = row["request"], row["result"]
        key = result["factor"]
        periods = result["periods"]
        if (
            req["params"]["end"] >= str(day)
            or req["rules"]["include_bj"] != bj
            or key.startswith("dragon.")
            or len(periods) != 3
            or not result["rank_ic"]
            or not all(v and v * result["rank_ic"] > 0 for v in periods)
        ):
            continue
        factors[key] = {
            "id": row["id"],
            "direction": 1 if result["rank_ic"] > 0 else -1,
        }
    if len(factors) != len(ids):
        raise Gap("请选择同市场、早于计算日且三段秩相关方向一致的不同因子实验")
    return factors


def values(db, day, bj, factors):
    """计算完整股票池上的因子，交易所内平均秩，缺项不重分配权重。"""
    if not factors:
        return {}
    fields, _, eligible = panel(db, day, Rules(include_bj=bj), 121)
    parts = {}
    for name, spec in factors.items():
        vector = (
            compute(name, fields)
            .where(eligible)
            .iloc[-1]
            .replace([float("inf"), float("-inf")], float("nan"))
            .dropna()
        )
        for _, group in vector.groupby(vector.index.str[:2]):
            if len(group) < 30:
                continue
            ranks = (group.rank() - 1) * 100 / (len(group) - 1)
            for symbol, score in ranks.items():
                parts.setdefault(symbol, {})[name] = round(
                    score if spec["direction"] > 0 else 100 - score, 3
                )
    return {
        s: {"score": round(sum(p.values()) / len(p), 2), "parts": p}
        for s, p in parts.items()
        if len(p) == len(factors)
    }

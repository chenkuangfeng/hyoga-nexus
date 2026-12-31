"""登录后显式发起滚动研究，不修改发布模型或历史快照。"""

from collections import defaultdict
from statistics import fmean

from ..review.source import Source
from .data import load
from .models import predict
from .study import stats, walk

VERSION = "dragon-2"


def evaluate(rows: list, omit: str, folds: int = 3, span: int = 10) -> dict:
    """逐折清除测试起点尚未退出的样本；各方法在相同可选集合上按日取前五。"""
    days = sorted({r["day"] for r in rows})
    output = []
    metrics = defaultdict(list)
    losses = defaultdict(list)
    for j in reversed(range(folds)):
        end = len(days) - j * span
        start = end - span
        if start < 1:
            continue
        first, last = days[start], days[end - 1]
        fit = [r for r in rows if "profit" in r and r["exit"] < first]
        test = [dict(r) for r in rows if first <= r["day"] <= last and r["eligible"]]
        info = {
            "start": first,
            "end": last,
            "train": len(fit),
            "test": len(test),
            "exit": max((r["exit"] for r in fit), default=None),
        }
        output.append(info)
        if not test:
            info["reason"] = "无净买验证样本"
            continue
        model = predict(fit, test)
        if "columns" not in model:
            info["reason"] = model["reason"]
            continue
        info.update(
            used=len(model["columns"]),
            through=model["through"],
            version=model["version"],
        )
        reduced = [{"features": r["features"]} for r in test]
        alternative = predict(fit, reduced, omit)
        if "columns" not in alternative:
            info["reason"] = "消融后" + alternative["reason"]
            continue
        info["removed"] = len(model["columns"]) - len(alternative["columns"])
        daily = defaultdict(list)
        for row, ablated in zip(test, reduced, strict=True):
            # 所有分数在看到验证标签之前生成；Brier 对全部可选样本计算。
            scores = {
                "规则": (row["score"], None),
                "LightGBM": (row["single"][0], row["single"][0]),
                "CatBoost": (row["single"][1], row["single"][1]),
                "组合": (row["priority"], row["estimate"]["win"] / 100),
                "消融": (ablated["priority"], ablated["estimate"]["win"] / 100),
            }
            daily[row["day"]].append((row, scores))
            for name, (_, p) in scores.items():
                if p is not None and "profit" in row:
                    losses[name].append((p - int(row["profit"] > 0)) ** 2)
        for group in daily.values():
            metrics["全部净买"].extend(r for r, _ in group)
            for name in group[0][1]:
                best = sorted(group, key=lambda x: (-x[1][name][0], x[0]["symbol"]))[:5]
                metrics[name].extend(r for r, _ in best)
    comparison = [
        dict(
            name=name,
            excluded=sum("profit" not in r for r in seq),
            brier=round(fmean(losses[name]), 5) if losses[name] else None,
            **stats(seq),
        )
        for name, seq in metrics.items()
    ]
    return {
        "folds": output,
        "comparison": comparison,
        "reason": None if comparison else "有效训练或测试数据不足，详见各折",
        "omit": omit,
        "version": VERSION,
    }


def run(source: Source, omit: str) -> dict:
    """重读当前计划内历史；实验明确保留回放修订口径。"""
    events, bars, pools, themes, finance, _, _, context, _, _ = load(source)
    _, rows, *_ = walk(source.days, events, bars, pools, themes, finance, context)
    return evaluate(rows, omit)

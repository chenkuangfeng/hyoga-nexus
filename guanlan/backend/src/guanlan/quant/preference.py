"""模型中心研究评分。仅处理已保存的样本外摘要，不写训练记录或改变发布资格。"""

from collections import defaultdict
from math import isfinite

from .targets import BINARY, MULTI, RISK

# 名称、分值、指标、零分端点、满分端点。分项先等权，再乘维度权重。
RUBRIC = (
    ("收益能力", 25, (("annual_excess", -0.1, 0.3),)),
    ("风险控制", 25, (("drawdown", 0.4, 0), ("sharpe", -1, 3))),
    ("预测能力", 15, (("rank_ic", -0.02, 0.08),)),
    ("预测稳定性", 15, (("icir", -0.2, 1), ("positive", 0.4, 0.8))),
    ("精选能力", 15, (("top10", 0.4, 0.7),)),
    ("交易成本与换手", 5, (("turnover", 0.5, 0),)),
)


def _score(row):
    contributions = []
    missing = []
    kind = row.get("target")
    rubric = list(RUBRIC)
    if kind in MULTI:
        rubric[2] = (
            "三分类预测",
            15,
            (("multi_brier", 2 / 3, 0), ("accuracy", 1 / 3, 1)),
        )
    elif kind in BINARY:
        rubric[2] = ("概率预测", 15, (("auc", 0.5, 1), ("brier", 0.25, 0)))
    elif kind in RISK | {"peak"}:
        rubric[2] = ("相对中位数误差改善", 15, (("mae_skill", -0.2, 0.5),))
    if kind in {"topk", "percentile"}:
        rubric[4] = ("排名命中", 15, (("hit_rate", 0, 1),))
    for label, weight, metrics in rubric:
        points = []
        for key, low, high in metrics:
            value = row.get(key)
            if value is None or not isfinite(value):
                missing.append(key)
            else:
                points.append(min(1, max(0, (value - low) / (high - low))))
        earned = (
            round(weight * sum(points) / len(metrics), 2)
            if len(points) == len(metrics)
            else None
        )
        contributions.append({"label": label, "weight": weight, "earned": earned})
    total = None if missing else round(sum(c["earned"] for c in contributions), 2)
    grade = (
        None
        if missing
        else next(
            g
            for cutoff, g in [(85, "A"), (70, "B"), (60, "C"), (0, "D")]
            if total >= cutoff
        )
    )
    return {
        "rubric": rubric,
        "score": total,
        "grade": grade,
        "parts": contributions,
        "missing": missing,
    }


def _risks(row, limit):
    """风险与分数独立。近期衰减只比较互不重叠的两个有效日窗口。"""
    flags = []
    if not row["passed"]:
        flags.append("未通过训练评估")
    if row["completed"] < row["total"]:
        flags.append("部分训练组未完成")
    if (row["trade_days"] or 0) < 60:
        flags.append("回测不足 60 个交易日")
    if row["annual_excess"] is not None and row["annual_excess"] <= 0:
        flags.append("扣费年化超额非正")
    if row["drawdown"] is not None and row["drawdown"] > limit:
        flags.append(f"最大回撤超过 {limit:.0%}")
    if row["blocked"]:
        flags.append("存在受阻订单，请核查交易状态")
    profits = [v for v in (row["months"] or {}).values() if v > 0]
    if len(row["months"] or {}) >= 3 and profits and max(profits) > sum(profits) * 0.6:
        flags.append("单月贡献超过全部正收益月份之和的 60%")
    periods = [p for p in row["periods"] or [] if p.get("rolling") is not None]
    if periods:
        recent = periods[-1]["rolling"]
        days = 0
        for previous, current in zip(periods[-2::-1], periods[:0:-1]):
            days += current["days"]
            if days >= 20:
                if previous["rolling"] > 0 and recent < previous["rolling"] * 0.5:
                    flags.append("最近 20 个有效日 Rank IC 低于前期窗口的一半")
                break
    return flags


def _identity(row):
    params = row["request"]["params"]
    learning = params["learning"]
    batch = learning["batch"]
    return (
        learning["series"],
        batch["dataset_id"],
        batch["mode"],
        params["end"],
        row["fingerprint"],
        row["evaluation_id"],
    )


def _advise(row, active, best):
    report = row["preference"]
    if row["active"]:
        return (
            "当前启用，存在风险需复核"
            if report["risks"] or report["missing"]
            else "当前启用"
        )
    if report["missing"]:
        return "指标不足，暂不排名"
    if report["risks"]:
        return "暂不推荐，先复核风险"
    if report["active_id"] is not None and not report["comparable"]:
        return "启用版不可比，需在同一区间重评"
    if report["score"] < 70:
        return "低于 B 级，继续观察"
    if active and report["score"] <= active["preference"]["score"]:
        return "未优于启用版，建议保留原版"
    if report["score"] != best:
        return "组内有更高分的可选版本"
    return "建议独立验证，暂不替换" if report["reused"] else "建议进入模拟验证"


def prioritize(rows: list[dict], drawdown_limit: float = 0.2) -> list[dict]:
    """为版本列表追加研究建议并移除计算中间列。缺报告的历史版本仍可查看。"""
    groups = defaultdict(list)
    enabled = {}
    windows = defaultdict(int)
    for row in rows:
        series = row["request"]["params"]["learning"]["series"]
        if row["active"]:
            enabled[series] = row
        if (
            row["state"] == "done"
            and row["completed"]
            and row["evaluation_id"]
            and row["fingerprint"]
        ):
            row["preference"] = {**_score(row), "risks": _risks(row, drawdown_limit)}
            key = _identity(row)
            groups[key].append(row)
            windows[key[:4]] += 1
        row.pop("months")
        row.pop("periods")
    for identity, versions in groups.items():
        active = enabled.get(identity[0])
        ranked = sorted(
            [
                r["preference"]["score"]
                for r in versions
                if r["preference"]["score"] is not None
            ],
            reverse=True,
        )
        ranks = {score: i for i, score in reversed(list(enumerate(ranked, 1)))}
        best = max(
            (
                r["preference"]["score"]
                for r in versions
                if not r["preference"]["risks"] and not r["preference"]["missing"]
            ),
            default=None,
        )
        group_id = min(r["id"] for r in versions)
        for row in versions:
            p = row["preference"]
            comparable = bool(
                active
                and active.get("preference")
                and _identity(active) == identity
                and not active["preference"]["missing"]
                and not p["missing"]
            )
            p.update(
                rank=ranks.get(p["score"]),
                size=len(ranked),
                group_id=group_id,
                reused=windows[identity[:4]] > 1,
                active_id=active["id"] if active else row.get("live_id"),
                comparable=comparable,
            )
            p["advice"] = _advise(row, active, best)
            p["candidate"] = bool(
                not row["active"]
                and not p["risks"]
                and best is not None
                and p["score"] == best
                and best >= 70
                and (
                    p["active_id"] is None
                    or (comparable and best > active["preference"]["score"])
                )
            )
    return rows

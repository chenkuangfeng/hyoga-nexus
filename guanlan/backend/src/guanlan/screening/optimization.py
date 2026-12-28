"""纯多头历史模型比较。权重以全部净值为分母，余量为零收益现金。"""

import numpy as np
from pydantic import BaseModel, Field

from ..watchlist import SymbolStr


class View(BaseModel, extra="forbid"):
    """对一只证券的单日超额收益假设，0.01 表示 1%。"""

    symbol: SymbolStr
    excess: float = Field(ge=-1, le=1)


class Limits(BaseModel, extra="forbid"):
    """各上限按总净值计，风险厌恶系数用于二次效用及均衡先验。"""

    exposure: float = Field(ge=0.01, le=1)
    single: float = Field(ge=0.01, le=1)
    sector: float = Field(ge=0.01, le=1)
    aversion: float = Field(ge=0.1, le=100)
    view: View | None = None


def shrink(returns):
    """以总体协方差的平均方差为目标，解析估算 Ledoit-Wolf 收缩强度。"""
    x = returns - returns.mean(axis=0)
    t, n = x.shape
    cov = x.T @ x / t
    target = np.eye(n) * cov.trace() / n
    spread = np.sum((cov - target) ** 2)
    noise = np.sum((x**2).T @ (x**2) / t - cov**2)
    alpha = float(np.clip(noise / (t * spread), 0, 1)) if spread else 0.0
    return cov * (1 - alpha) + target * alpha, alpha


def simplex(v, total, cap):
    """对共同偏移量二分，使截断后的非负分量合计为 total。"""
    lo, hi = v.min() - cap, v.max()
    for _ in range(54):
        mid = (lo + hi) / 2
        w = np.clip(v - mid, 0, cap)
        if w.sum() > total:
            lo = mid
        else:
            hi = mid
    return w


def project(v, groups, limits):
    """锁定超过行业上限的组后，剩余预算只能提高未锁定组权重。"""
    free = np.ones(len(v), dtype=bool)
    w = np.zeros_like(v, dtype=float)
    total = limits.exposure
    while free.any():
        w[free] = simplex(v[free], total, limits.single)
        over = [g for g in groups if free[g[0]] and w[g].sum() > limits.sector + 1e-11]
        if not over:
            break
        for g in over:
            w[g] = simplex(v[g], limits.sector, limits.single)
            free[g] = False
            total -= limits.sector
    return w


def utility(cov, mu, groups, limits):
    """投影梯度最大化均值减风险惩罚，迭代超限时拒绝输出近似解。"""
    w = project(np.zeros(len(mu)), groups, limits)
    scale = np.linalg.eigvalsh(cov)[-1]
    for _ in range(500):
        nxt = project(w + (mu / limits.aversion - cov @ w) / scale, groups, limits)
        if np.max(abs(nxt - w)) < 1e-8:
            return nxt
        w = nxt
    return None


def parity(cov):
    """循环更新正根，使各分量的方差贡献相等，最终归一化。"""
    w = 1 / np.sqrt(cov.diagonal())
    for _ in range(300):
        for i, v in enumerate(cov.diagonal()):
            b = cov[i] @ w - v * w[i]
            w[i] = 2 / (b + np.sqrt(b * b + 4 * v))
        if np.max(abs(w * (cov @ w) - 1)) < 1e-8:
            return w / w.sum()
    return None


def hierarchy(cov):
    """单链接相关距离排序，再递归二分，按两子组逆方差分配。"""
    sd = np.sqrt(cov.diagonal())
    distance = 1 - cov / np.outer(sd, sd)
    clusters = [[i] for i in range(len(cov))]
    while len(clusters) > 1:
        _, a, b = min(
            (min(distance[i, j] for i in left for j in right), a, b)
            for a, left in enumerate(clusters)
            for b, right in enumerate(clusters)
            if a < b
        )
        clusters[a] += clusters.pop(b)

    def variance(ids):
        q = 1 / cov.diagonal()[ids]
        q /= q.sum()
        return q @ cov[np.ix_(ids, ids)] @ q

    weights = np.ones(len(cov))
    while clusters:
        ids = clusters.pop()
        if len(ids) < 2:
            continue
        k = len(ids) // 2
        left, right = ids[:k], ids[k:]
        x, y = variance(left), variance(right)
        weights[left] *= y / (x + y)
        weights[right] *= x / (x + y)
        clusters.extend([left, right])
    return weights


def compare(returns, symbols, sectors, limits):
    """检查容量后比较同样本模型。显式观点采用等权均衡先验和等方差观点误差。"""
    groups = [
        [i for i, s in enumerate(sectors) if s == name] for name in sorted(set(sectors))
    ]
    errors = []
    if limits.sector < limits.exposure and set(sectors) & {"未知", "多行业"}:
        errors.append("行业归属不唯一或缺失，无法核验行业上限")
    if len(symbols) * limits.single < limits.exposure - 1e-10:
        errors.append("单股上限合计低于股票总敞口")
    if (
        sum(min(len(g) * limits.single, limits.sector) for g in groups)
        < limits.exposure - 1e-10
    ):
        errors.append("各行业在单股和行业上限下的合计容量不足")
    if limits.view and limits.view.symbol not in symbols:
        errors.append("观点证券不在组合内")
    if np.any(returns.std(axis=0) < 1e-10):
        errors.append("存在无波动证券，无法可靠比较")
    if errors:
        return {"errors": errors}
    cov, alpha = shrink(returns)
    if np.linalg.eigvalsh(cov)[0] <= 1e-14:
        return {"errors": ["协方差矩阵退化，无法比较"]}
    models = {"均值方差": utility(cov, returns.mean(axis=0), groups, limits)}
    for name, target in (("风险平价投影", parity(cov)), ("HRP 投影", hierarchy(cov))):
        models[name] = (
            project(target * limits.exposure, groups, limits)
            if target is not None
            else None
        )
    if limits.view:
        i = symbols.index(limits.view.symbol)
        prior = limits.aversion * cov.mean(axis=1)
        posterior = prior + cov[:, i] * (limits.view.excess - prior[i]) / (
            2 * cov[i, i]
        )
        models["Black-Litterman"] = utility(cov, posterior, groups, limits)
    rows = []
    for name, w in models.items():
        if (
            w is None
            or abs(w.sum() - limits.exposure) > 1e-7
            or w.min() < 0
            or w.max() > limits.single + 1e-7
            or any(w[g].sum() > limits.sector + 1e-7 for g in groups)
        ):
            errors.append(name + " 未收敛或未通过约束校验")
            continue
        rows.append(
            {
                "name": name,
                "weights": w.tolist(),
                "volatility": float(np.sqrt(w @ cov @ w)),
            }
        )
    return {"shrinkage": alpha, "rows": rows, "errors": errors, "sectors": sectors}

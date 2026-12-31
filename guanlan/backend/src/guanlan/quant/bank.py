"""扩展公式的封闭算子集。只解释随代码发布的步骤，不接受外部公式。"""

import ast
import operator
import re
from functools import lru_cache

import numpy as np
import pandas as pd

from .formula_bank import FORMULAS

BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_,
}
COMPARE = {
    ast.Gt: operator.gt,
    ast.Lt: operator.lt,
    ast.Eq: operator.eq,
    ast.LtE: operator.le,
    ast.GtE: operator.ge,
}
LABELS = {
    "OPEN": "开盘价",
    "CLOSE": "收盘价",
    "HIGH": "最高价",
    "LOW": "最低价",
    "VOLUME": "成交量",
    "AMOUNT": "成交额",
    "VWAP": "成交均价",
    "RET": "收益率",
    "DBM": "开盘下行动量",
    "DTM": "开盘上行动量",
    "MKT": "市场与规模、价值代理",
    "BANCHMARKINDEXCLOSE": "沪深300",
    "CAP": "总市值",
    "RETURNS": "收益率",
}
OPS = {
    "CORR": "滚动相关",
    "RANK": "截面排名",
    "DELTA": "变化量",
    "DELAY": "历史滞后",
    "SUM": "区间合计",
    "MEAN": "滚动均值",
    "SMA": "递推平滑",
    "TSRANK": "时序排名",
    "DECAYLINEAR": "线性加权",
    "STD": "波动率",
    "COUNT": "条件计数",
    "IF": "条件分支",
    "REGSLOPE": "趋势斜率",
    "REGBETA": "下行敏感度",
    "HIGHDAY": "距最高点天数",
    "LOWDAY": "距最低点天数",
    "WMA": "加权平均",
    "RANGESTD": "累计离差极差与标准差之比",
    "INDNEUTRALIZE": "历史行业内去均值",
    "MAX": "取最大值",
    "MIN": "取最小值",
    "TSMAX": "区间最高值",
    "TSMIN": "区间最低值",
    "LOG": "自然对数",
    "ABS": "绝对值",
    "SIGN": "方向",
    "SUMIF": "条件合计",
    "COVIANCE": "协方差",
    "CUMPROD": "累计连乘",
    "FILTER": "条件过滤",
    "MA": "移动平均",
    "REGRESI": "三因子回归残差",
    "LESSTHAN": "比较大小",
    "SCALE": "截面缩放",
    "TSARGMIN": "最低值位置",
    "CORRELATION": "滚动相关",
}


@lru_cache(maxsize=256)
def steps(key):
    """解析内置步骤，固定窗口保留原始公式的小数参数，执行时四舍五入。"""
    return ast.parse(FORMULAS[key]).body


def metadata(key):
    formula = FORMULAS[key]
    tokens = list(
        dict.fromkeys(
            s.upper().replace("_", "") for s in re.findall(r"[a-zA-Z_]+", formula)
        )
    )
    fields = "、".join(LABELS[t] for t in tokens if t in LABELS)
    ops = "、".join(OPS[t] for t in tokens if t in OPS)
    note = "。行业层级统一采用本地历史行业近似" if "INDNEUTRALIZE" in tokens else ""
    if key == "GTJA.030":
        note = "。规模与价值使用滞后市值和市净率分组近似"
    return {
        "group": "国泰君安 Alpha191" if key.startswith("GTJA.") else "Alpha101 扩展",
        "formula": formula,
        "description": f"{fields}的组合信号，计算包括{ops or '算术变换'}{note}。",
    }


def residual(x, market, size, value, n):
    """三因子时间序列回归，逐窗口求当日残差，缺行不提前填值。"""
    a = np.column_stack([np.ones(len(x)), market, size, value])
    y = x.to_numpy()
    result = x.copy() * np.nan
    for i in range(n, len(x) + 1):
        reg = a[i - n : i]
        valid = np.isfinite(y[i - n : i]).all(axis=0)
        if (
            not valid.any()
            or not np.isfinite(reg).all()
            or np.linalg.matrix_rank(reg) < 4
        ):
            continue
        b = y[i - n : i, valid]
        result.iloc[i - 1, valid] = (
            b[-1] - reg[-1] @ np.linalg.lstsq(reg, b, rcond=None)[0]
        )
    return result


def operation(name, x, *args):
    """面板时序算子使用向后完整窗口，排名为同日截面或窗口内百分位。"""
    from .factors import _call

    name = name.upper().replace("_", "")
    if name == "CUMPROD":
        return x.cumprod()
    if name == "RANK":
        return (
            x.replace([np.inf, -np.inf], np.nan)
            .rank(axis=1, pct=True)
            .where(x.count(axis=1) >= 30, axis=0)
        )
    if name == "SCALE":
        return _call("cs_scale", x)
    if name in ("SIGN", "LOG", "ABS"):
        return _call(name.lower(), x)
    y = args[0]
    if name == "INDNEUTRALIZE":
        out = x.copy()
        for day in x.index:
            row = x.loc[day]
            out.loc[day] = row - row.groupby(y.loc[day]).transform("mean")
        return out
    if name == "FILTER":
        return x.where(y.fillna(False))
    if name == "IF":
        return pd.DataFrame(
            np.where(x.fillna(False), y, args[1]), index=x.index, columns=x.columns
        ).where(x.notna())
    if name == "LESSTHAN":
        return (x < y).astype(float).where(x.notna() & y.notna())
    if name in ("MAX", "MIN"):
        if isinstance(y, int) and y >= 2:
            return getattr(x.rolling(y), name.lower())()
        return (np.maximum if name == "MAX" else np.minimum)(x, y)
    if name == "REGRESI":
        return residual(x, *args)
    if name == "SUMIF":
        return x.where(y.fillna(False), 0).where(y.notna()).rolling(args[1]).sum()
    if name == "SMA":
        return (
            x.ewm(alpha=args[1] / y, adjust=False, min_periods=y)
            .mean()
            .where(x.notna())
        )
    n = max(1, int(args[-1] + 0.5))
    if name in ("CORR", "CORRELATION", "COVIANCE"):
        return _call("ts_cov" if name == "COVIANCE" else "ts_corr", x, y, n)
    if name == "REGBETA":
        r = x.rolling(n, min_periods=20)
        return (r.cov(y) / y.rolling(n, min_periods=20).var()).where(
            np.arange(len(x))[:, None] * np.ones(x.shape) >= n - 1
        )
    if name == "RANGESTD":
        return x.rolling(n).apply(
            lambda a: (
                np.ptp(np.cumsum(a - a.mean())) / a.std() if a.std() > 0 else np.nan
            ),
            raw=True,
        )
    if name == "COUNT":
        return x.astype(float).rolling(n).sum()
    if name == "WMA":
        weights = 0.9 ** np.arange(n - 1, -1, -1)
        return x.rolling(n).apply(lambda a: a @ weights / weights.sum(), raw=True)
    if name in ("LOWDAY", "HIGHDAY"):
        return n - _call("ts_argmin" if name == "LOWDAY" else "ts_argmax", x, n)
    aliases = {
        "TSMIN": "min",
        "TSMAX": "max",
        "TSARGMIN": "argmin",
        "MA": "mean",
        "REGSLOPE": "slope",
        "DECAYLINEAR": "decay_linear",
        "TSRANK": "rank",
    }
    return _call("ts_" + aliases.get(name, name.lower()), x, n)


def calculate(key, f):
    """在单次因子计算内复用临时列，行业、基准等不齐时返回缺失。"""
    close = f["close"]
    missing = close * np.nan
    local = {}

    def field(s):
        if s in local:
            return local[s]
        k = s.lower()
        if k in f:
            return f[k]
        if k.startswith("adv"):
            return f["volume"].rolling(int(k[3:])).mean()
        if k in ("ret", "returns"):
            return close.pct_change(fill_method=None)
        if k in ("industry", "sector", "subindustry"):
            return f.get("sector", missing)
        if k == "cap":
            return f.get("VAL.market_cap", missing)
        if k in ("dtm", "dbm"):
            o = f["open"]
            d = o.diff()
            return (
                np.maximum(f["high"] - o, d).where(d > 0, 0)
                if k == "dtm"
                else np.maximum(o - f["low"], -d).where(d < 0, 0)
            ).where(d.notna())
        if k in ("mkt", "smb", "hml"):
            return f[k].iloc[:, 0] if k in f else missing.iloc[:, 0]
        if k in ("amount", "banchmarkindexopen", "banchmarkindexclose"):
            return missing
        raise ValueError("未知字段 " + s)

    def read(t):
        if isinstance(t, ast.Name):
            return field(t.id)
        if isinstance(t, ast.Constant):
            return t.value
        if isinstance(t, ast.UnaryOp):
            return -read(t.operand)
        if isinstance(t, ast.Call):
            return operation(t.func.id, *(read(arg) for arg in t.args))
        if isinstance(t, ast.BinOp):
            return BINARY[type(t.op)](read(t.left), read(t.right))
        if isinstance(t, ast.Compare):
            x, y = read(t.left), read(t.comparators[0])
            return (
                COMPARE[type(t.ops[0])](x, y)
                .astype("boolean")
                .where(pd.notna(x) & pd.notna(y))
            )
        raise ValueError("未注册的公式节点")

    for line in steps(key):
        result = read(line.value)
        if isinstance(line, ast.Assign):
            local[line.targets[0].id] = result
    return result.astype(float).replace([np.inf, -np.inf], np.nan).where(close.notna())

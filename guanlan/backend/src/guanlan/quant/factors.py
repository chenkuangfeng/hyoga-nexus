"""交易日 × 证券矩阵。仅解释注册公式，所有滚动窗口向后看且要求完整。"""

import ast
import operator
from functools import lru_cache

import numpy as np
import pandas as pd
import talib
from talib import abstract

from ..dragon.factors import CATALOG
from . import bank, library
from .descriptions import describe
from .expressions import ALPHA101
from .supplement import EXTRA


def _qlib():
    """Qlib 默认 Alpha158。VWAP 与 K 线保持同一复权尺度。"""
    out = {
        "KMID": "(close-open)/open",
        "KLEN": "(high-low)/open",
        "KMID2": "(close-open)/(high-low+1e-12)",
    }
    for key, num in {
        "KUP": "high-ts_greater(open,close)",
        "KLOW": "ts_less(open,close)-low",
        "KSFT": "2*close-high-low",
    }.items():
        out[key] = f"({num})/open"
        out[key + "2"] = f"({num})/(high-low+1e-12)"
    for field in ("open", "high", "low", "vwap"):
        out[field.upper() + "0"] = field + "/close"
    rolling = {
        "ROC": "ts_delay(close,N)/close",
        "MA": "ts_mean(close,N)/close",
        "STD": "ts_std(close,N)/close",
        "BETA": "ts_slope(close,N)/close",
        "RSQR": "ts_r2(close,N)",
        "RESI": "ts_residual(close,N)/close",
        "MAX": "ts_max(high,N)/close",
        "MIN": "ts_min(low,N)/close",
        "QTLU": "ts_quantile(close,N,0.8)/close",
        "QTLD": "ts_quantile(close,N,0.2)/close",
        "RANK": "ts_rank(close,N)",
        "RSV": "(close-ts_min(low,N))/(ts_max(high,N)-ts_min(low,N)+1e-12)",
        "IMAX": "ts_argmax(high,N)/N",
        "IMIN": "ts_argmin(low,N)/N",
        "IMXD": "(ts_argmax(high,N)-ts_argmin(low,N))/N",
        "CORR": "ts_corr(close,log(volume+1),N)",
        "CORD": "ts_corr(close/ts_delay(close,1),log(volume/ts_delay(volume,1)+1),N)",
        "CNTP": "ts_mean(up(close),N)",
        "CNTN": "ts_mean(down(close),N)",
        "CNTD": "ts_mean(sign(ts_delta(close,1)),N)",
        "VMA": "ts_mean(volume,N)/(volume+1e-12)",
        "VSTD": "ts_std(volume,N)/(volume+1e-12)",
    }
    x = "abs(close/ts_delay(close,1)-1)*volume"
    rolling["WVMA"] = f"ts_std({x},N)/(ts_mean({x},N)+1e-12)"
    for prefix, k in (("", "close"), ("V", "volume")):
        d = f"ts_delta({k},1)"
        for side, n in (
            ("P", f"ts_greater({d},0)"),
            ("N", f"ts_greater(-{d},0)"),
            ("D", d),
        ):
            rolling[prefix + "SUM" + side] = f"ts_sum({n},N)/(ts_sum(abs({d}),N)+1e-12)"
    for name, expr in rolling.items():
        for n in (5, 10, 20, 30, 60):
            out[f"{name}{n}"] = expr.replace("N", str(n))
    return out


QLIB = _qlib()
ALPHA360 = {
    "A360." + k.upper() + str(i): (f"ts_delay({k},{i})" if i else k)
    + ("/(volume+1e-12)" if k == "volume" else "/close")
    for k in ("open", "close", "high", "low", "vwap", "volume")
    for i in range(60)
}
BASE = (
    "KMID",
    "KLEN",
    "KUP",
    "KLOW",
    "KSFT",
    "VWAP0",
    "ROC5",
    "ROC10",
    "ROC20",
    "MA5",
    "MA10",
    "MA20",
    "STD5",
    "STD20",
    "RSV20",
    "VMA5",
    "VMA20",
    "CNTD20",
    "SUMD20",
    "VSUMD20",
)
OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


def _call(name, x, *args):
    """计算白名单里的时序、横截面和数学算子。缺失窗口不进行前向填充。"""
    if name in ("abs", "log", "sign"):
        return {"abs": np.abs, "log": np.log, "sign": np.sign}[name](x)
    if name in ("up", "down"):
        delta = x.diff()
        return (
            (delta.gt(0) if name == "up" else delta.lt(0))
            .astype(float)
            .where(delta.notna())
        )
    if name in ("quesval", "quesval2"):
        y, a, b = args
        return pd.DataFrame(
            np.where(x < y, a, b), index=y.index, columns=y.columns
        ).where(y.notna() & pd.notna(x))
    if name in ("cs_rank", "cs_scale"):
        x = x.replace([np.inf, -np.inf], np.nan)
        result = (
            x.rank(axis=1, method="min", pct=True)
            if name == "cs_rank"
            else x.div(x.abs().sum(axis=1).replace(0, 1), axis=0)
        )
        return result.where(x.count(axis=1) >= 30, axis=0)
    y = args[0]
    if name in ("pow1", "pow2"):
        return (
            np.sign(x) * x.abs().pow(y)
            if name == "pow1"
            else (np.sign(x) * x.abs().pow(y)).where((x >= 0) | (y % 1 == 0))
        )
    if name in ("ts_less", "ts_greater"):
        return (np.minimum if name == "ts_less" else np.maximum)(x, y)
    pair = name in ("ts_corr", "ts_cov")
    n = args[1] if pair else y
    if not isinstance(n, int) or not 1 <= n <= 512:
        raise ValueError("非法窗口")
    if pair:
        return x.rolling(n).corr(y) if name == "ts_corr" else x.rolling(n).cov(y)
    if name == "ts_delay":
        return x.shift(n)
    if name == "ts_delta":
        return x.diff(n)
    r = x.rolling(n)
    if name in {"ts_max", "ts_min", "ts_mean", "ts_std", "ts_sum"}:
        return getattr(r, name[3:])()
    if name == "ts_rank":
        return r.rank(pct=True)
    if name == "ts_quantile":
        return r.quantile(args[1])
    t = np.arange(1, n + 1, dtype=float)
    centered = t - t.mean()

    def reduce(a):
        if name == "ts_decay_linear":
            return a @ t / t.sum()
        if name == "ts_product":
            return np.prod(a)
        if name == "ts_argmin":
            return np.argmin(a) + 1
        if name == "ts_argmax":
            return np.argmax(a) + 1
        slope = a @ centered / (centered @ centered)
        if name == "ts_slope":
            return slope
        if name == "ts_residual":
            return a[-1] - a.mean() - slope * centered[-1]
        if name == "ts_r2":
            return (
                np.nan
                if np.ptp(a) == 0
                else slope * slope * (centered @ centered) / (n * np.var(a))
            )
        raise ValueError("未注册算子")

    return r.apply(reduce, raw=True)


def _read(node, fields):
    if (
        isinstance(node, ast.Compare)
        and len(node.ops) == 1
        and isinstance(node.ops[0], ast.Lt)
    ):
        a, b = _read(node.left, fields), _read(node.comparators[0], fields)
        return (a < b).astype(float).where(a.notna() & b.notna())
    if isinstance(node, ast.Name):
        return fields[node.id]
    if isinstance(node, ast.Constant) and type(node.value) in (float, int):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_read(node.operand, fields)
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        return OPS[type(node.op)](_read(node.left, fields), _read(node.right, fields))
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and not node.keywords
    ):
        return _call(node.func.id, *(_read(a, fields) for a in node.args))
    raise ValueError("非法因子表达式")


@lru_cache
def registry():
    """事件专属特征引用龙虎榜原编号，避免混入全市场训练。"""
    items = {}
    for group, source in (
        ("Qlib Alpha158", QLIB),
        ("Qlib Alpha360", ALPHA360),
        ("vn.py Alpha101", ALPHA101),
    ):
        for key, expr in source.items():
            items[key] = {"group": group, "formula": expr}
    for fn in talib.get_functions():
        f = abstract.Function(fn)
        for i, out in enumerate(f.output_names):
            items[f"TA.{fn}.{out}"] = {
                "group": "TA-Lib · " + f.info["group"],
                "formula": f.info["display_name"] + " " + str(dict(f.parameters)),
                "output": i,
            }
    items.update(EXTRA)
    for row in CATALOG:
        items["dragon." + row["id"]] = {
            "group": "龙虎榜 · " + row["category"],
            "formula": row["name"],
        }
    for key, item in items.items():
        item["description"] = describe(key, item["formula"])
    items.update({k: bank.metadata(k) for k in bank.FORMULAS})
    groups = {
        "FLOW": "资金",
        "SECTOR": "行业",
        "VALUE": "估值与规模",
        "QUALITY": "质量与成长",
        "LIMIT": "涨停行为",
        "RISK": "风险",
        "SENT": "市场状态",
    }
    for key, (description, _) in library.LOCAL.items():
        items[key] = {
            "group": groups[key.split(".")[0]],
            "description": description,
            "formula": description,
        }
    for key, item in items.items():
        deps = library.requirements(key)
        if deps:
            item["requires"] = sorted(deps)
        if key in library.ALIASES:
            item["alias"] = library.ALIASES[key]
        if key in library.WARNINGS:
            item["warning"] = library.WARNINGS[key]
        if key.startswith("SENT."):
            item["warning"] = "同日共享，无横截面区分度"
    return items


def compute(key, fields):
    """计算单个注册因子。TA-Lib 按连续区间重新预热，禁用动态代码。"""
    key = library.ALIASES.get(key, key)
    with np.errstate(all="ignore"):
        if key in bank.FORMULAS:
            return bank.calculate(key, fields)
        if key in library.LOCAL:
            return library.local(key, fields).replace([np.inf, -np.inf], np.nan)
        if key.startswith("X."):
            from .custom import EXTERNAL, expression

            return _read(
                expression(key),
                fields | {k: fields[v] for k, v in EXTERNAL.items() if v in fields},
            ).replace([np.inf, -np.inf], np.nan)
        if key in EXTRA:
            return fields[key] if key in fields else fields["close"] * np.nan
        if key.startswith("TA."):
            name = key.split(".")[1]
            index = registry()[key]["output"]
            out = fields["close"].copy() * np.nan
            for symbol in out.columns:
                data = pd.DataFrame(
                    {
                        k: v[symbol]
                        for k, v in fields.items()
                        if k in ("open", "close", "high", "low", "volume")
                    }
                )
                valid = data.notna().all(axis=1)
                for _, chunk in data[valid].groupby((~valid).cumsum()):
                    if name == "MAVP":
                        chunk = chunk.assign(periods=14.0)
                    result = abstract.Function(name)(chunk)
                    out.loc[chunk.index, symbol] = np.asarray(
                        result.iloc[:, index] if result.ndim == 2 else result,
                        dtype=float,
                    )
        else:
            formula = QLIB.get(key) or ALPHA360.get(key) or ALPHA101[key]
            out = _read(ast.parse(formula, mode="eval").body, fields)
        return out.replace([np.inf, -np.inf], np.nan)


def known(key: str) -> bool:
    """内置列查目录，冻结的自定义列在执行前重新验证。"""
    if key.startswith("X."):
        from .custom import expression

        try:
            expression(key)
        except ValueError:
            return False
        return True
    return key in registry()

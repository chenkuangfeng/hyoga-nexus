"""因子集与策略共用版本库。条件树只解释注册算子，历史与当天使用相同评分。"""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .factors import known

FIELDS = {
    "close",
    "open",
    "volume",
    "amount",
    "turnover",
    "均价5",
    "均价20",
    "均价60",
    "量比",
    "前20日最高",
    "20日涨幅",
    "波动率",
}


def valid(key):
    return key in FIELDS or (known(key) and not key.startswith("dragon."))


class Condition(BaseModel, extra="forbid", allow_inf_nan=False):
    """叶子比较因子与常数或另一因子，分支按全部或任一合并。"""

    field: str = "close"
    op: Literal[">", "<", ">=", "<=", "=", "上穿", "下穿"] = ">"
    value: float | str = 0.0
    join: Literal["全部", "任一"] = "全部"
    children: list["Condition"] | None = Field(None, max_length=20)

    def keys(self, depth=0):
        if depth > 4:
            raise ValueError("条件最多五层")
        if self.children is not None:
            return [k for child in self.children for k in child.keys(depth + 1)]
        return [self.field] + ([self.value] if isinstance(self.value, str) else [])


class Weight(BaseModel, extra="forbid", allow_inf_nan=False):
    field: str
    weight: float = Field(1, ge=-1000, le=1000)


class Recipe(BaseModel, extra="forbid", allow_inf_nan=False):
    """策略保存可展开的完整条件和权重，模型固定到具体研究版本。"""

    name: str = Field(min_length=1, max_length=48, pattern=r"\S")
    kind: Literal["因子组合", "规则", "多因子", "模型", "混合"]
    scenario: str = Field("", max_length=120)
    features: list[str] = Field(default_factory=list, max_length=360)
    include_bj: bool = False
    amount: int = Field(0, ge=0, le=10000000)
    symbols: list[str] = Field(default_factory=list, max_length=6000)
    indices: list[Literal["000300", "000905", "000016"]] = Field(
        default_factory=list, max_length=3
    )
    concepts: list[str] = Field(default_factory=list, max_length=100)
    min_cap: float = Field(0, ge=0, le=1e9)
    sectors: list[str] = Field(default_factory=list, max_length=100)
    age: int = Field(0, ge=0, le=10000)
    entry: Condition = Field(default_factory=lambda: Condition(children=[]))
    exit: Condition = Field(default_factory=lambda: Condition(children=[]))
    weights: list[Weight] = Field(default_factory=list, max_length=60)
    topk: int = Field(10, ge=1, le=50)
    cadence: Literal["按交易日", "每周", "每月"] = "按交易日"
    interval: int = Field(1, ge=1, le=252)
    rank_exit: int = Field(30, ge=0, le=6000)
    holding: int = Field(0, ge=0, le=1260)
    loss: float = Field(0, ge=0, le=100)
    trailing: float = Field(0, ge=0, le=100)
    profit: float = Field(0, ge=0, le=1000)
    drawdown: float = Field(0, ge=0, le=100)
    allocation: Literal["等权", "固定金额", "按评分", "波动率倒数"] = "等权"
    fixed: float = Field(10000, gt=0, le=1e12)
    cap: float = Field(100, gt=0, le=100)
    sector_cap: float = Field(100, gt=0, le=100)
    trend: int = Field(0, ge=0, le=250)
    breadth: float = Field(0, ge=0, le=100)
    streak: int = Field(0, ge=0, le=100)
    volatility: float = Field(0, ge=0, le=100)

    @model_validator(mode="after")
    def check(self):
        if self.kind == "因子组合":
            if (
                not self.features
                or any(
                    not w.weight or w.field not in self.features for w in self.weights
                )
                or len({w.field for w in self.weights}) != len(self.weights)
                or len(set(self.features)) != len(self.features)
                or any(not known(k) or k.startswith("dragon.") for k in self.features)
            ):
                raise ValueError("无效因子组合")
            return self
        keys = self.entry.keys() + self.exit.keys()
        models = [w for w in self.weights if w.field.startswith("#")]
        factors = [w.field for w in self.weights if not w.field.startswith("#")]
        if (
            len(keys) > 60
            or not all(map(valid, keys + factors))
            or any(not w.weight for w in self.weights)
        ):
            raise ValueError("条件或权重无效")
        if len(models) > 5 or any(
            not w.field[1:].isdecimal() or len(w.field) > 18 for w in models
        ):
            raise ValueError("模型编号无效")
        if (
            (self.kind == "模型" and (not models or factors))
            or (self.kind == "多因子" and not factors)
            or (models and self.kind not in ("混合", "模型"))
        ):
            raise ValueError("请检查策略评分类型")
        return self


class Execution(BaseModel, extra="forbid", allow_inf_nan=False):
    """运行期覆盖和搜索空间不回写策略版本。费率和滑点以基点表示。"""

    engine: Literal["快速", "精细"] = "精细"
    start: date | None = None
    minimum: float = Field(5, ge=0, le=10000)
    slip: float = Field(0, ge=0, le=500)
    historic_tax: bool = True
    tax: float = Field(5, ge=0, le=500)
    transfer: float = Field(0.1, ge=0, le=100)
    capacity: float = Field(1, gt=0, le=100)
    benchmark: str = "同池等权"
    overrides: dict[str, float] = Field(default_factory=dict, max_length=12)
    search: dict[str, list[float]] = Field(default_factory=dict, max_length=6)
    holdout: int = Field(30, ge=10, le=50)

    @model_validator(mode="after")
    def check(self):
        import math

        allowed = {
            "topk",
            "interval",
            "loss",
            "profit",
            "holding",
            "rank_exit",
            "trailing",
            "drawdown",
            "cap",
            "sector_cap",
            "breadth",
            "volatility",
        }
        if (
            not (self.overrides.keys() | self.search.keys()) <= allowed
            or not 1 <= math.prod(map(len, self.search.values())) <= 100
        ):
            raise ValueError("搜索范围无效")
        for key, items in {
            **{k: [v] for k, v in self.overrides.items()},
            **self.search,
        }.items():
            for value in items:
                Recipe(name="检查", kind="规则", **{key: value})
        return self

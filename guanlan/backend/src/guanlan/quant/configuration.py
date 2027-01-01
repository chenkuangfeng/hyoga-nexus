"""研究参数白名单。训练与推理共用有序特征和预测口径。"""

import itertools
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from ..selection.engine import Rules
from .factors import BASE, known
from .strategy import Execution, Recipe
from .targets import CLASSIFIERS


class Segments(BaseModel, extra="forbid"):
    """固定区间按自然日闭区间输入，训练、验证和测试依次排列。"""

    train: tuple[date, date]
    valid: tuple[date, date]
    test: tuple[date, date]

    @model_validator(mode="after")
    def ordered(self):
        values = (*self.train, *self.valid, *self.test)
        if any(a >= b for a, b in itertools.pairwise(values)):
            raise ValueError("训练、验证和测试时间段必须严格有序")
        return self


class Handler(BaseModel, extra="forbid"):
    """数据集列、标签、截面处理和分段，不含模型参数。"""

    features: list[str] = Field(
        default_factory=lambda: list(BASE), min_length=1, max_length=360
    )
    horizon: int = Field(5, ge=1, le=60)
    target: Literal[
        "excess",
        "return",
        "up",
        "threshold",
        "peak",
        "adverse",
        "percentile",
        "outperform",
        "barrier",
        "volatility",
        "direction",
        "topk",
        "industry_excess",
    ] = "excess"
    threshold_pct: float = Field(3, ge=0, le=1000)
    neutral_pct: float = Field(1, gt=0, lt=100)
    top_k: int = Field(10, ge=1, le=6000)
    profit_pct: float = Field(8, gt=0, le=1000)
    loss_pct: float = Field(4, gt=0, lt=100)
    scale_barriers: bool = False
    transform: Literal["原始", "MAD", "标准化", "行业中性", "市值中性"] = "原始"
    missing: Literal["剔除", "截面中位数"] = "剔除"
    segments: Segments | None = None
    folds: int = Field(3, ge=2, le=5)
    train_pct: int = Field(50, ge=40, le=80)

    @model_validator(mode="after")
    def validate_columns(self):
        """拒绝事件特征和重复列。"""
        if self.target in {"barrier", "volatility"} and self.horizon < 2:
            raise ValueError("三重障碍和波动率至少需要两个交易日")
        if self.target == "barrier" and self.scale_barriers and self.loss_pct >= 50:
            raise ValueError("启用波动调整时止损幅度须小于 50%")
        if len(set(self.features)) != len(self.features) or any(
            k.startswith("dragon.") or not known(k) for k in self.features
        ):
            raise ValueError("无效或重复的通用因子")
        return self


class Pool(BaseModel, extra="forbid"):
    """单选来源，同类成员合并，再应用市场和样本条件。"""

    scope: Literal[
        "all", "watch", "symbols", "index", "industry", "concept", "dragon"
    ] = "all"
    groups: list[int] = Field(default_factory=list, max_length=100)
    fixed: bool = False
    subjects: list[str] = Field(default_factory=list, max_length=100)
    indices: list[Literal["000300", "000905", "000016"]] = Field(
        default_factory=list, max_length=3
    )
    symbols: list[str] = Field(default_factory=list, max_length=6000)
    dragon_days: int = Field(default=5, strict=True, ge=1, le=250)
    age: int = Field(0, ge=0, le=10000)

    @model_validator(mode="after")
    def codes(self):
        import re

        for active, items in [
            (self.scope == "index", self.indices),
            (self.scope == "symbols", self.symbols),
            (self.scope in ("industry", "concept"), self.subjects),
        ]:
            if active != bool(items):
                raise ValueError("股票范围与所选成员不匹配")
        if self.scope != "watch" and (self.groups or self.fixed):
            raise ValueError("分组仅适用于自选股")
        if any(not x.strip() or len(x) > 100 for x in self.subjects):
            raise ValueError("成分名称无效")
        if any(not re.fullmatch(r"(SH|SZ|BJ)\.\d{6}", s) for s in self.symbols):
            raise ValueError("请使用 SH.600000 格式")
        self.symbols = list(dict.fromkeys(self.symbols))
        return self


class ModelOptions(BaseModel, extra="forbid"):
    """模型配置只允许选择数据集和训练方式。"""

    dataset_id: int = Field(gt=0)
    mode: Literal["unified", "stock", "industry"] = "unified"
    description: str = Field("", max_length=200)
    skip_short: bool = True


class Batch(ModelOptions):
    """服务端展开的数据集范围。"""

    pool: Pool = Field(default_factory=Pool)


class Universe(BaseModel, extra="forbid"):
    """日线样本市场及流动性要求。"""

    include_bj: bool = False
    amount: int = Field(10000, ge=0, le=10000000)


class Dataset(BaseModel, extra="forbid"):
    """冻结数据选择定义，不复制本地行情。"""

    name: str = Field(min_length=1, max_length=48, pattern=r"\S")
    pool: Pool = Field(default_factory=Pool)
    description: str = Field("", max_length=200)
    rules: Universe
    days: int = Field(ge=85, le=1260)
    end: date | None = None
    learning: Handler

    @model_validator(mode="after")
    def validate_segments(self):
        if (
            self.end
            and self.learning.segments
            and self.end < self.learning.segments.test[1]
        ):
            raise ValueError("测试区间超出截止日")
        return self


class Learning(Handler):
    """系列用于版本切换，学习器参数不改变信号单位。"""

    batch: Batch | None = None
    series: str = Field("通用", pattern=r"^[\w-]{1,32}$")
    algorithm: Literal["LightGBM", "Ridge", "CatBoost", "XGBoost"] = "LightGBM"
    max_age: int = Field(0, ge=0, le=3650)
    learning_rate: float = Field(0.1, gt=0, le=1)
    num_leaves: int = Field(31, ge=2, le=256)
    trees: int = Field(48, ge=5, le=500)
    depth: int = Field(4, ge=2, le=12)
    alpha: float = Field(1, gt=0, le=100000)

    @model_validator(mode="after")
    def check(self):
        if self.target in CLASSIFIERS and self.algorithm == "Ridge":
            raise ValueError("概率和三分类目标需要分类器")
        return self

    @property
    def scope(self):
        return "market:" + self.series


class Experiment(BaseModel, extra="forbid"):
    """区间按所选市场共同交易日计，结束日不可超出已收盘范围。"""

    kind: Literal[
        "factor",
        "diagnostic",
        "study",
        "monitor",
        "mine",
        "replay",
        "optimize",
        "market",
        "personal",
        "signal",
        "portfolio",
        "strategy",
        "pick",
        "search",
    ]

    @model_validator(mode="after")
    def study_limit(self):
        if (
            self.kind in ("study", "monitor", "mine")
            and len(self.learning.features) > 12
        ):
            raise ValueError("每次对比或消融最多 12 列")
        return self

    pool: Pool | None = None
    set_id: int | None = Field(None, gt=0)
    recipe_id: int | None = Field(None, gt=0)
    recipe: Recipe | None = None
    execution: Execution = Field(default_factory=Execution)
    horizon: int = Field(5, ge=1, le=60)
    groups: int = Field(5, ge=2, le=20)
    peer: str | None = None
    preprocess: Literal["原始", "MAD", "标准化", "行业中性", "市值中性"] = "原始"
    rules: Rules = Field(default_factory=lambda: Rules(include_bj=False))
    learning: Learning = Field(default_factory=Learning)
    version: int | None = Field(None, gt=0)
    symbol: str | None = Field(None, pattern=r"^(SH|SZ|BJ)\.[0-9]{6}$")
    days: int = Field(120, ge=45, le=1260)
    end: date | None = None
    factor: str = Field("ROC20", max_length=196)
    event_factor: str | None = Field(None, max_length=20)
    event_market: Literal["SH", "SZ", "BJ"] = "SH"
    n_drop: int = Field(2, ge=0, le=50)
    stop: float = Field(0, ge=0, le=100)
    grid: list[
        Literal[
            "5/1",
            "5/2",
            "5/5",
            "10/1",
            "10/2",
            "10/5",
            "20/1",
            "20/2",
            "20/5",
            "30/1",
            "30/2",
            "30/5",
            "50/1",
            "50/2",
            "50/5",
        ]
    ] = Field(default_factory=list, max_length=5)
    close_cost: float = Field(10, ge=0, le=500)
    account: float = Field(1000000, gt=0, le=1e12)
    cost: float = Field(10, ge=0, le=500)

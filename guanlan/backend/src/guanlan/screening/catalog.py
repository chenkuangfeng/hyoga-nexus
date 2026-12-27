"""对外只接受目录键，列名与计算表达式全部由服务端定义。"""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator


@dataclass(frozen=True)
class Metric:
    """百分比按百分点输入输出，金额保持原币。"""

    category: str
    label: str
    unit: str
    dataset: str
    expression: str
    daily: bool


METRICS: dict[str, Metric] = {}


def register(category: str, dataset: str, fields: dict, *, daily: bool = True):
    """注册普通列或固定的 SQL 投影，供引擎和条件编辑器共享。"""
    for key, (label, unit, *expr) in fields.items():
        METRICS[key] = Metric(
            category, label, unit, dataset, expr[0] if expr else key, daily
        )


register(
    "行情",
    "日线",
    {
        "close": ("收盘价", "元", "closing"),
        "change_pct": ("涨跌幅", "%"),
        "turnover": ("换手率", "%"),
        "amount": ("成交额", "元"),
        "volume": ("成交量", "股"),
        "amplitude": ("振幅", "%"),
        "high": ("最高价", "元"),
        "low": ("最低价", "元"),
    },
)
register(
    "技术",
    "技术指标",
    {
        **{k: (k.upper(), "元") for k in ("ma5", "ma10", "ma20", "dif", "dea", "macd")},
        **{k: ("KDJ." + k.upper(), "点") for k in "kdj"},
        "rsi14": ("RSI14", "点"),
        "boll_upper": ("布林上轨", "元"),
        "boll_mid": ("布林中轨", "元"),
        "boll_lower": ("布林下轨", "元"),
    },
)
register(
    "筹码",
    "筹码分布",
    {
        "profit_ratio": ("获利比例", "%"),
        "average_cost": ("平均成本", "元"),
        "concentration": ("90% 集中度", "%"),
    },
)
register(
    "资金",
    "资金分档",
    {
        key: (name + "净流入", "元", f"max(net) FILTER (WHERE bucket='{name}')")
        for key, name in [
            ("main_net", "主力"),
            ("large_net", "大单"),
            ("huge_net", "超大单"),
        ]
    },
)
register(
    "估值",
    "估值",
    {
        "pe": ("市盈率", "倍"),
        "pb": ("市净率", "倍"),
        "ps": ("市销率", "倍"),
        "dividend_yield": ("股息率", "%"),
        "market_cap": ("总市值", "元"),
        "float_cap": ("流通市值", "元"),
    },
)
register(
    "估值",
    "股本",
    {
        "total_shares": ("总股本", "股"),
        "tradable_shares": ("流通股本", "股"),
        "free_float": ("自由流通股本", "股"),
    },
    daily=False,
)
register(
    "财务",
    "指标",
    {
        k: (v, "%")
        for k, v in {
            "roe": "净资产收益率",
            "revenue_yoy": "营收同比",
            "profit_yoy": "净利润同比",
            "gross_margin": "毛利率",
            "net_margin": "净利率",
        }.items()
    },
    daily=False,
)
register(
    "财务",
    "资产负债表",
    {"debt_ratio": ("资产负债率", "%", "liabilities/nullif(assets,0)")},
    daily=False,
)
register(
    "股东",
    "股东户数",
    {
        "holders": ("股东户数", "户"),
        "holder_change": (
            "户数环比",
            "%",
            "holders::numeric/nullif(lag(holders) OVER (PARTITION BY symbol ORDER BY business_date),0)-1",
        ),
    },
    daily=False,
)
register(
    "股东",
    "股东机构",
    {
        "institution": (
            "前十股东中机构持股比例",
            "%",
            "sum(ratio) FILTER (WHERE list_type='top10' AND type ~ '机构|基金|法人|社保|证券|保险|信托')",
        )
    },
    daily=False,
)
register(
    "股东",
    "股东增减持",
    {
        "increase": ("增持记录", "次", "count(*) FILTER (WHERE side LIKE '增%%')"),
        "decrease": ("减持记录", "次", "count(*) FILTER (WHERE side LIKE '减%%')"),
    },
)
register(
    "事件",
    "六类池",
    {
        "upper_limit": ("涨停记录", "次", "count(*) FILTER (WHERE pool='涨停')"),
        "streak": ("连板数", "板", "max(streak) FILTER (WHERE pool='涨停')"),
    },
)
for key, name in [("lhb", "龙虎榜"), ("buyback", "回购"), ("unlock", "股份解禁")]:
    register("事件", name, {key: (name + "记录", "次", "count(*)")})

Logic = Literal["all", "any"]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=48)
]


class Rule(BaseModel, extra="forbid", allow_inf_nan=False):
    """单条件。窗口按最近 N 个交易日，指标间操作要求单位相同。"""

    field: str
    op: Literal[
        "gt",
        "ge",
        "lt",
        "le",
        "eq",
        "between",
        "above",
        "below",
        "cross_up",
        "cross_down",
        "high",
        "low",
        "multiple",
        "top",
    ]
    value: float = 0
    upper: float = 0
    other: str | None = None
    days: int = Field(default=1, ge=1, le=250, strict=True)
    mode: Logic = "all"

    @model_validator(mode="after")
    def validate_rule(self):
        metric = METRICS.get(self.field)
        if not metric:
            raise ValueError("unknown metric")
        if self.op in {"above", "below", "cross_up", "cross_down"}:
            other = METRICS.get(self.other)
            if (
                not other
                or other.unit != metric.unit
                or other.daily != metric.daily
                or self.field == self.other
            ):
                raise ValueError("incompatible metrics")
        elif self.other is not None:
            raise ValueError("unexpected operand")
        if self.op == "between" and self.upper < self.value:
            raise ValueError("invalid range")
        if self.op == "top" and (not 0 < self.value <= 100 or self.days != 1):
            raise ValueError("invalid rank")
        if self.op == "multiple" and (self.field != "volume" or self.value <= 0):
            raise ValueError("invalid multiple")
        if self.op in ("high", "low") and self.days < 2:
            raise ValueError("invalid period")
        if not metric.daily and (
            self.days != 1 or self.op in ("cross_up", "cross_down")
        ):
            raise ValueError("report has no daily history")
        return self


class Group(BaseModel, extra="forbid"):
    """组内全部满足或任一满足。"""

    logic: Logic = "all"
    rules: list[Rule] = Field(min_length=1, max_length=12)


class Screen(BaseModel, extra="forbid"):
    """同类范围取并集，不同范围取交集。"""

    universe: bool = False
    exclude_st: bool = False
    exclude_suspended: bool = False
    markets: list[Literal["SH", "SZ", "BJ", "HK"]] = Field(
        default_factory=list, max_length=4
    )
    groups: list[Annotated[int, Field(gt=0, le=2**63 - 1, strict=True)]] = Field(
        default_factory=list, max_length=50
    )
    boards: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(
        default_factory=list, max_length=50
    )
    logic: Logic = "all"
    blocks: list[Group] = Field(min_length=1, max_length=6)

"""个人工作台的显式订阅与可版本化策略。"""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from ..collection.catalog import FEEDS, OWNER, PUBLIC
from ..watchlist import SymbolStr

PRIVATE = sorted(set(OWNER) - PUBLIC)
Name = Annotated[str, Field(min_length=1, max_length=80)]
Days = Annotated[int, Field(ge=1, le=7305)]
RULES = ("连板", "人气", "关注席位", "重点题材", "异动")


class Template(BaseModel, extra="forbid"):
    """天数按自然日计算，动态池另按完整交易日历确定回补边界。"""

    windows: dict[str, Days] = Field(min_length=1, max_length=32)
    source: str = "auto"
    automatic: bool = False

    @model_validator(mode="after")
    def valid(self):
        if not set(self.windows) <= set(PRIVATE) or self.source not in {"auto", *FEEDS}:
            raise ValueError("invalid_input")
        return self


class Demand(BaseModel, extra="forbid"):
    """手工、成分和临时授权互斥，临时授权只允许指定标的和闭区间。"""

    name: Name
    tier: Literal["deep", "light", "temporary"]
    symbols: list[SymbolStr] = Field(default_factory=list, max_length=500)
    group: Name | None = None
    template: Template | None = None
    start: date | None = None
    end: date | None = None
    ttl: int = Field(default=7, ge=1, le=365)

    @field_validator("symbols", mode="before")
    @classmethod
    def symbols_with_exchange(cls, items):
        """导入清单兼容代码.市场，落库始终使用市场.代码。"""
        if not isinstance(items, list):
            raise ValueError("invalid_input")  # noqa: TRY004 -- Pydantic 通过 ValueError 返回 422
        result = []
        for item in items:
            if not isinstance(item, str):
                raise ValueError("invalid_input")  # noqa: TRY004 -- 同上
            code, _, exchange = item.strip().upper().partition(".")
            result.append(
                f"{exchange}.{code}" if code.isdigit() else item.strip().upper()
            )
        return result

    @model_validator(mode="after")
    def valid(self):
        if bool(self.symbols) == bool(self.group):
            raise ValueError("invalid_input")
        if self.tier == "temporary":
            if (
                self.group
                or not self.template
                or self.template.automatic
                or not self.start
                or not self.end
                or not 0 <= (self.end - self.start).days < 7305
            ):
                raise ValueError("invalid_input")
        elif self.start or self.end:
            raise ValueError("invalid_input")
        if (
            self.tier == "light"
            and self.template
            and set(self.template.windows)
            & {"文件", "分钟", "利润表", "资产负债表", "现金流量表"}
        ):
            raise ValueError("invalid_input")
        self.symbols = sorted(set(self.symbols))
        return self


class Rule(BaseModel, extra="forbid"):
    """只匹配当前市场日的本地公开事实。"""

    enabled: bool = False
    priority: int = Field(default=10, ge=0, le=999)
    limit: int = Field(default=50, ge=1, le=300)
    lifetime: int = Field(default=20, ge=1, le=250)
    threshold: float = Field(default=2, gt=0, le=10000)
    values: list[Name] = Field(default_factory=list, max_length=100)
    history: int = Field(default=250, ge=1, le=1250)
    template: Template = Template(
        windows={"日线": 365, "复权因子": 365, "资金分档": 365}
    )


class Options(BaseModel, extra="forbid"):
    """限额按单实例计算，磁盘保留量由部署方设置。"""

    disabled: list[str] = Field(default_factory=list)
    cap: int = Field(default=300, ge=1, le=300)
    deep: Template = Template(
        windows={
            **dict.fromkeys(
                [
                    "日线",
                    "复权因子",
                    "利润表",
                    "资产负债表",
                    "现金流量表",
                    "指标",
                    "股东机构",
                    "预告快报",
                    "公司行动",
                    "资金分档",
                ],
                3652,
            ),
            "文件": 1826,
            "调研": 365,
            "风险事件": 365,
            "研报预测": 183,
        }
    )
    light: Template = Template(windows={"日线": 1095, "复权因子": 1095, "指标": 1095})
    rules: dict[str, Rule] = {
        "连板": Rule(),
        "人气": Rule(threshold=50, lifetime=10),
        "关注席位": Rule(lifetime=30),
        "重点题材": Rule(),
        "异动": Rule(threshold=0.08, lifetime=10),
    }

    @model_validator(mode="after")
    def valid(self):
        if set(self.light.windows) & {
            "文件",
            "分钟",
            "利润表",
            "资产负债表",
            "现金流量表",
        }:
            raise ValueError("invalid_input")
        if set(self.rules) - set(RULES) or set(self.disabled) - set(FEEDS):
            raise ValueError("invalid_input")
        return self

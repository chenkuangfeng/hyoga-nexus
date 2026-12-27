"""版本内容由严格校验的参数构成。分档数组按阈值升序，分值从最低区间开始。"""

import itertools
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

Period = Annotated[int, Field(ge=1, le=500)]
Points = Annotated[float, Field(ge=0, le=100)]
Positive = Annotated[float, Field(gt=0)]
NAMES = ("ma", "macd", "vol", "rsi", "kdj", "boll")


class Params(BaseModel):
    """同时供日线采集和评分使用的指标参数。"""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, validate_default=True
    )
    ma: tuple[Period, Period, Period, Period] = (5, 10, 20, 60)
    macd: tuple[Period, Period, Period] = (12, 26, 9)
    kdj: tuple[Period, Period, Period] = (9, 3, 3)
    rsi: Period = 14
    rsi_flat: Points = 50
    kdj_initial: Points = 50
    kdj_flat: Points = 50
    macd_multiplier: Positive = 2
    boll: tuple[Period, Positive] = (20, 2)


class Rules(Params):
    """权重为零即停用。每个模块按其配置的原始可得满分归一化。"""

    weights: dict[str, Points] = dict(zip(NAMES, (25, 20, 20, 15, 10, 10)))
    min_days: Annotated[int, Field(ge=65, le=5000)] = 65
    ma_lags: tuple[Period, Period, Period] = (1, 5, 5)
    ma_points: tuple[Points, ...] = (3, 4, 4, 5, 2, 4, 3)
    macd_points: tuple[Points, ...] = (4, 3, 5, 3, 3, 2)
    cross_days: Period = 3
    macd_zero: float = 0
    volume_ma: tuple[Period, Period, Period] = (5, 10, 20)
    volume_days: Period = 5
    share_days: Period = 5
    up_bounds: tuple[float, ...] = (1, 1.5, 3)
    up_points: tuple[Points, ...] = (5, 8, 10, 6)
    flat_points: Points = 4
    down_bounds: tuple[float, ...] = (0.8, 1.5)
    down_points: tuple[Points, ...] = (5, 2, 0)
    volume_points: tuple[Points, Points] = (2, 3)
    share_bounds: tuple[float, ...] = (0.3, 0.4, 0.5, 0.6, 0.7)
    share_points: tuple[Points, ...] = (0, 1, 2, 3, 4, 5)
    rsi_bounds: tuple[float, ...] = (30, 35, 45, 50, 55, 70, 80)
    rsi_points: tuple[Points, ...] = (1, 3, 5, 8, 12, 15, 11, 6)
    k_bounds: tuple[float, float] = (20, 80)
    kdj_points: tuple[Points, ...] = (3, 2, 2, 1, 2)
    boll_bounds: tuple[float, float, float, float, float] = (0, 0.3, 0.5, 0.7, 1.1)
    boll_upper: float = 1
    boll_points: tuple[Points, ...] = (0, 2, 5, 8, 10, 7, 4)
    boll_flat: Points = 5
    bias: tuple[float, float] = (0.08, 0.20)
    surge_days: Period = 5
    surge: float = 0.25
    stall_volume: Positive = 3
    stall_range: tuple[float, float] = (0, 0.02)
    drop_volume: Positive = 2
    drop: float = -0.05
    shadow: float = 0.60
    amplitude: float = 0.05
    divergence_days: Period = 19
    risk_points: tuple[Points, ...] = (4, 6, 5, 5, 8, 4, 5)
    risk_cap: Annotated[float, Field(ge=0, le=20)] = 20
    grades: tuple[Points, ...] = (40, 50, 60, 70, 80, 90)
    trend: tuple[float, float, float, float] = (-15, -5, 5, 15)

    @property
    def maxima(self) -> dict[str, float]:
        """互斥部分只取一个最高分，独立部分相加。"""
        return {
            "ma": sum(self.ma_points),
            "macd": sum(self.macd_points),
            "vol": max(*self.up_points, *self.down_points, self.flat_points)
            + sum(self.volume_points)
            + max(self.share_points),
            "rsi": max(self.rsi_points),
            "kdj": sum(self.kdj_points),
            "boll": max(*self.boll_points, self.boll_flat),
        }

    @model_validator(mode="after")
    def validate_rules(self):
        if (
            set(self.weights) != set(NAMES)
            or abs(sum(self.weights.values()) - 100) > 1e-10
        ):
            raise ValueError("指标权重总和必须为 100")
        for name, size in {
            "ma_points": 7,
            "macd_points": 6,
            "kdj_points": 5,
            "boll_points": 7,
            "risk_points": 7,
            "grades": 6,
        }.items():
            if len(getattr(self, name)) != size:
                raise ValueError(f"{name} 应配置 {size} 项")
        for name in ("up", "down", "share", "rsi"):
            if (
                len(getattr(self, name + "_points"))
                != len(getattr(self, name + "_bounds")) + 1
            ):
                raise ValueError(f"{name} 分值数应为阈值数加一")
        for seq in (
            self.ma,
            self.macd[:2],
            self.volume_ma,
            self.up_bounds,
            self.down_bounds,
            self.share_bounds,
            self.rsi_bounds,
            self.k_bounds,
            self.boll_bounds,
            self.grades,
            self.trend,
        ):
            if any(a >= b for a, b in itertools.pairwise(seq)):
                raise ValueError("周期或分档须严格递增")
        if (
            not self.boll_bounds[-2] < self.boll_upper < self.boll_bounds[-1]
            or self.stall_range[0] > self.stall_range[1]
        ):
            raise ValueError("区间配置无效")
        if not 0 <= self.shadow <= 1 or not 0 <= self.amplitude:
            raise ValueError("影线比例或振幅无效")
        if any(not 0 <= x <= 1 for x in self.share_bounds) or any(
            not 0 <= x <= 100 for x in (*self.k_bounds, *self.rsi_bounds)
        ):
            raise ValueError("指标阈值超出范围")
        if any(self.weights[k] and not v for k, v in self.maxima.items()):
            raise ValueError("启用模块的原始满分必须大于零")
        return self

    @property
    def warmup(self) -> int:
        """预热包含回看窗口最早一日所需的 EMA 和均线历史。"""
        a, _, c, d = self.ma
        fast, medium, long = self.ma_lags
        return max(
            self.min_days,
            a + fast,
            c + medium,
            d + long,
            self.macd[1]
            + self.macd[2]
            - 1
            + max(self.divergence_days, self.cross_days),
            self.kdj[0] + self.cross_days,
            self.rsi + 1,
            self.boll[0],
            self.volume_ma[-1],
            self.share_days + 1,
            self.volume_days + 1,
            self.surge_days + 1,
        )

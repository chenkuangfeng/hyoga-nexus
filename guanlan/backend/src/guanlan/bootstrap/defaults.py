"""系统必需记录的默认值。只列全新库所需的内置项，不包含用户授权或历史任务。"""

from collections.abc import Iterator
from dataclasses import dataclass


@dataclass(frozen=True)
class Default:
    """按固定表名、业务主键及默认列描述单条记录。"""

    table: str
    key: str | bool
    values: dict

    @property
    def label(self) -> str:
        """日志只显示内置标识，禁止记录配置内容。"""
        return f"{self.table}.{self.key}" if isinstance(self.key, str) else self.table


def _daily(time: str, weekdays: bool = False) -> dict:
    return {"time": time, "weekdays_only": weekdays}


_LIVE = {"expression": "*/5 9-11,13-15 * * 1-5"}
QUALITY_TIME = "02:00"
_PLANS = {
    "base": _daily("07:00"),
    "live": _LIVE,
    "close": _daily("16:00", True),
    "capital": _daily("17:00", True),
    "finance": _daily("20:00"),
    "other": _daily("21:00"),
    "quality": {"time": QUALITY_TIME},
}

_STANDARD = "按数据集和市场独立配置，默认关闭。"
_TASKS = {
    "reference": ("基础与市场", _STANDARD),
    "prices": ("行情与交易", "日线、指数、复权因子与分钟线等盘后量价采集。"),
    "flows": ("资金与榜单", _STANDARD),
    "reports": ("财务与估值", _STANDARD),
    "events": ("股东与事件", _STANDARD),
    "macro": ("宏观与汇率", "利率曲线、宏观经济指标发布与汇率。"),
    "boards": ("板块与指数", "板块行情、成员、资金、估值和中证调样公告。"),
    "media": ("新闻与互动", "自选股新闻、交易所互动问答、投票与机构参与度。"),
    "cross": ("跨市场与衍生品", "AH 股比价、转债正股比价及价值序列。"),
    "funds": ("基金与机构", "沪深 ETF 份额、基金持仓、行业配置与互联互通机构统计。"),
    "universe": ("全市场行情", "沪深京共享日线与复权因子，历史初始化需手动触发。"),
    "quotes": (
        "全市场快照",
        "按沪深京名录批量更新最新行情，定时仅在已确认的交易时段执行。",
    ),
    "realtime": ("实时与盘中", "行情快照、分钟线、热榜与市场汇总等实时数据。"),
}


def _timing(code: str) -> tuple[str, dict]:
    if code == "quotes":
        return "cron", {**_LIVE, "requests_per_minute": 60}
    if code == "realtime":
        return "interval", {"unit": "minutes", "every": 15, "requests_per_minute": 60}
    if code in {"boards", "media", "cross", "funds", "universe"}:
        time = "18:30" if code == "universe" else "19:30"
        return "daily", {**_daily(time, True), "requests_per_minute": 30}
    return "daily", _daily("18:30")


def records() -> Iterator[Default]:
    """复用新库口径。执行器未授权任何数据集，新时钟无下次运行时间。"""
    for code, config in _PLANS.items():
        yield Default(
            "collection_plan",
            code,
            {
                "schedule_type": "cron" if code == "live" else "daily",
                "config": config,
                "managed": False,
                "enabled": False,
            },
        )
    for code, (name, description) in _TASKS.items():
        kind, config = _timing(code)
        yield Default(
            "schedule_task",
            code,
            {
                "name": name,
                "description": description,
                "kind": "collection",
                "network": True,
                "enabled": False,
                "schedule_type": kind,
                "schedule_config": config,
            },
        )
    yield Default("collection_sources", True, {"options": {"disabled": []}})
    yield Default("collection_settings", True, {"pick_days": 5})
    yield Default("selection_settings", True, {"spec": {}})

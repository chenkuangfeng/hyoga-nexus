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

def records() -> Iterator[Default]:
    """复用新库口径。默认不授权任何数据集，新时钟无下次运行时间。"""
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
    yield Default("collection_sources", True, {"options": {"disabled": []}})
    yield Default("collection_settings", True, {"pick_days": 5})
    yield Default("selection_settings", True, {"spec": {}})

"""统一计划任务调度配置、频率解析（每日定时/固定间隔/5位Cron）与触发时间计算。"""

from __future__ import annotations

import calendar
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

DEFAULT_TIMEZONE = "Asia/Shanghai"
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_CRON_PART_RE = re.compile(r"^[0-9*,/-]+$")


class ScheduleError(ValueError):
    """计划调度频率或参数非法时抛出稳定错误码。"""


def _parse_cron_field(
    raw: str, minimum: int, maximum: int, *, is_dow: bool = False
) -> tuple[set[int], bool]:
    """解析单个 5 位 Cron 字段，返回合法取值集合与是否为通配符 `*`。"""
    text = raw.strip()
    if not text or not _CRON_PART_RE.match(text):
        raise ScheduleError("invalid_schedule")
    is_wildcard = text == "*"
    values: set[int] = set()

    for segment in text.split(","):
        if not segment:
            raise ScheduleError("invalid_schedule")
        if "/" in segment:
            parts = segment.split("/")
            if len(parts) != 2 or not parts[1].isdigit():
                raise ScheduleError("invalid_schedule")
            base, step_str = parts
            step = int(step_str)
            if step <= 0:
                raise ScheduleError("invalid_schedule")
        else:
            base, step = segment, 1

        if base == "*":
            start, end = minimum, maximum
        elif "-" in base:
            bounds = base.split("-")
            if len(bounds) != 2 or not bounds[0].isdigit() or not bounds[1].isdigit():
                raise ScheduleError("invalid_schedule")
            start, end = int(bounds[0]), int(bounds[1])
            if start < minimum or end > maximum or start > end:
                raise ScheduleError("invalid_schedule")
        elif base.isdigit():
            start = int(base)
            if start < minimum or start > maximum:
                raise ScheduleError("invalid_schedule")
            end = maximum if "/" in segment else start
        else:
            raise ScheduleError("invalid_schedule")

        for val in range(start, end + 1, step):
            values.add(0 if (is_dow and val == 7) else val)

    if not values:
        raise ScheduleError("invalid_schedule")
    return values, is_wildcard


def _parse_cron_expression(expression: str) -> dict[str, Any]:
    """解析标准 5 位 Cron（分 时 日 月 周），校验范围与语法。"""
    parts = expression.strip().split()
    if len(parts) != 5:
        raise ScheduleError("invalid_schedule")
    minutes, _ = _parse_cron_field(parts[0], 0, 59)
    hours, _ = _parse_cron_field(parts[1], 0, 23)
    doms, dom_wild = _parse_cron_field(parts[2], 1, 31)
    months, _ = _parse_cron_field(parts[3], 1, 12)
    dows, dow_wild = _parse_cron_field(parts[4], 0, 7, is_dow=True)
    return {
        "expression": " ".join(parts),
        "minutes": sorted(minutes),
        "hours": sorted(hours),
        "doms": doms,
        "dom_wild": dom_wild,
        "months": months,
        "dows": dows,
        "dow_wild": dow_wild,
    }


def validate_schedule(
    schedule_type: str, schedule_config: dict[str, Any]
) -> dict[str, Any]:
    """校验并规范化调度频率配置，支持 daily / interval / cron 三种模式。"""
    if not isinstance(schedule_config, dict):
        raise ScheduleError("invalid_schedule")

    if schedule_type == "daily":
        raw_time = schedule_config.get("time")
        if not isinstance(raw_time, str):
            raise ScheduleError("invalid_schedule")
        match = _TIME_RE.match(raw_time.strip())
        if not match:
            raise ScheduleError("invalid_schedule")
        weekdays_only = schedule_config.get("weekdays_only", False)
        if not isinstance(weekdays_only, bool):
            raise ScheduleError("invalid_schedule")
        return {
            "time": f"{match.group(1)}:{match.group(2)}",
            "weekdays_only": weekdays_only,
        }

    if schedule_type == "interval":
        every = schedule_config.get("every")
        unit = schedule_config.get("unit")
        if isinstance(every, bool) or not isinstance(every, int):
            raise ScheduleError("invalid_schedule")
        if unit == "minutes":
            if not (15 <= every <= 1440):
                raise ScheduleError("invalid_schedule")
        elif unit == "hours":
            if not (1 <= every <= 168):
                raise ScheduleError("invalid_schedule")
        else:
            raise ScheduleError("invalid_schedule")
        return {"every": every, "unit": unit}

    if schedule_type == "cron":
        raw_expr = schedule_config.get("expression")
        if not isinstance(raw_expr, str):
            raise ScheduleError("invalid_schedule")
        parsed = _parse_cron_expression(raw_expr)
        # 校验表达式在未来 4 年内确实能产生有效触发时刻（拦截如 2 月 31 日等死表达式）
        next_runs(
            "cron", {"expression": parsed["expression"]}, datetime.now(UTC), count=1
        )
        return {"expression": parsed["expression"]}

    raise ScheduleError("invalid_schedule")


def describe_schedule(schedule_type: str, schedule_config: dict[str, Any]) -> str:
    """将调度配置格式化为清晰的中文频率说明。"""
    if schedule_type == "daily":
        prefix = "工作日" if schedule_config.get("weekdays_only") else "每天"
        return f"{prefix} {schedule_config.get('time', '00:00')}"
    if schedule_type == "interval":
        unit = "分钟" if schedule_config.get("unit") == "minutes" else "小时"
        return f"每 {schedule_config.get('every')} {unit}"
    if schedule_type == "cron":
        return f"Cron · {schedule_config.get('expression', '')}"
    return schedule_type


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _ceil_next_minute(dt: datetime) -> datetime:
    """返回严格大于 dt 的下一个整分钟时刻。"""
    return dt.replace(second=0, microsecond=0) + timedelta(minutes=1)


def _cron_day_matches(spec: dict[str, Any], dt: datetime) -> bool:
    """标准 Cron 日期匹配：dom 与 dow 均受限时取并集，否则取受限项。"""
    dom_ok = dt.day in spec["doms"]
    cron_dow = (dt.weekday() + 1) % 7  # Python Mon=0..Sun=6 -> Cron Sun=0, Mon=1..Sat=6
    dow_ok = cron_dow in spec["dows"]
    if spec["dom_wild"] and spec["dow_wild"]:
        return True
    if spec["dom_wild"]:
        return dow_ok
    if spec["dow_wild"]:
        return dom_ok
    return dom_ok or dow_ok


def next_runs(
    schedule_type: str,
    schedule_config: dict[str, Any],
    after: datetime,
    count: int = 3,
    tz_name: str = DEFAULT_TIMEZONE,
) -> list[datetime]:
    """计算给定时刻之后未来 `count` 次精确触发时间（返回 UTC datetime 列表）。"""
    if count <= 0:
        return []
    tz = ZoneInfo(tz_name or DEFAULT_TIMEZONE)
    base_utc = _to_utc(after)

    if schedule_type == "daily":
        match = _TIME_RE.match(str(schedule_config.get("time", "")))
        if not match:
            raise ScheduleError("invalid_schedule")
        hour, minute = int(match.group(1)), int(match.group(2))
        weekdays_only = bool(schedule_config.get("weekdays_only", False))
        local_base = base_utc.astimezone(tz)
        results: list[datetime] = []
        day_cursor = local_base.date()
        for _ in range(366 * 4):
            candidate = datetime(
                day_cursor.year,
                day_cursor.month,
                day_cursor.day,
                hour,
                minute,
                tzinfo=tz,
            )
            if candidate > local_base and (
                not weekdays_only or candidate.weekday() < 5
            ):
                results.append(candidate.astimezone(UTC))
                if len(results) >= count:
                    return results
            day_cursor += timedelta(days=1)
        raise ScheduleError("invalid_schedule")

    if schedule_type == "interval":
        every = schedule_config.get("every")
        unit = schedule_config.get("unit")
        if not isinstance(every, int) or every <= 0 or unit not in {"minutes", "hours"}:
            raise ScheduleError("invalid_schedule")
        step = timedelta(minutes=every) if unit == "minutes" else timedelta(hours=every)
        # 固定间隔对齐整分钟后顺序递推
        anchor = base_utc.replace(second=0, microsecond=0)
        return [anchor + step * i for i in range(1, count + 1)]

    if schedule_type == "cron":
        spec = _parse_cron_expression(str(schedule_config.get("expression", "")))
        cursor = _ceil_next_minute(base_utc.astimezone(tz))
        limit = cursor + timedelta(days=366 * 4)
        results = []

        while cursor <= limit and len(results) < count:
            if cursor.month not in spec["months"]:
                next_month = cursor.month + 1
                year = cursor.year + (1 if next_month > 12 else 0)
                month = 1 if next_month > 12 else next_month
                cursor = datetime(year, month, 1, 0, 0, tzinfo=tz)
                continue

            if not _cron_day_matches(spec, cursor):
                last_day = calendar.monthrange(cursor.year, cursor.month)[1]
                if cursor.day < last_day:
                    cursor = datetime(
                        cursor.year, cursor.month, cursor.day + 1, 0, 0, tzinfo=tz
                    )
                else:
                    next_month = cursor.month + 1
                    year = cursor.year + (1 if next_month > 12 else 0)
                    month = 1 if next_month > 12 else next_month
                    cursor = datetime(year, month, 1, 0, 0, tzinfo=tz)
                continue

            if cursor.hour not in spec["hours"]:
                next_hours = [h for h in spec["hours"] if h > cursor.hour]
                if next_hours:
                    cursor = cursor.replace(
                        hour=next_hours[0], minute=spec["minutes"][0]
                    )
                else:
                    cursor = (cursor + timedelta(days=1)).replace(hour=0, minute=0)
                continue

            if cursor.minute not in spec["minutes"]:
                next_mins = [m for m in spec["minutes"] if m > cursor.minute]
                if next_mins:
                    cursor = cursor.replace(minute=next_mins[0])
                else:
                    cursor = (cursor + timedelta(hours=1)).replace(minute=0)
                continue

            results.append(cursor.astimezone(UTC))
            cursor = cursor + timedelta(minutes=1)

        if len(results) < count:
            raise ScheduleError("invalid_schedule")
        return results

    raise ScheduleError("invalid_schedule")

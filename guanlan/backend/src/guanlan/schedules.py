"""统一计划任务调度配置、频率解析（每日定时/固定间隔/5位Cron）与数据库管理服务。"""

from __future__ import annotations

import calendar
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from psycopg import Connection
from psycopg.types.json import Jsonb

from .collection.catalog import OWNERS, Selection, available_markets
from .service import audit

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


def _serialize_job_brief(row: dict | None) -> dict | None:
    if not row:
        return None
    return {
        "id": row["id"],
        "kind": row["kind"],
        "schedule_code": row["schedule_code"],
        "trigger_type": row["trigger_type"],
        "created": row["created"],
        "finished_at": row["finished_at"],
        "state": row["state"],
        "progress": row["progress"],
        "error": row["error"],
    }


def _legacy_progress(db, jobs):
    """旧任务没有分组进度，只聚合各计划最后一次的终态明细。"""
    missing = {j["id"]: j for j in jobs if j and not j["dataset_progress"]
               and j["state"] in ("partial", "failed", "succeeded")}
    if not missing:
        return
    for row in db.execute(
        """SELECT j.id,i->>'dataset' dataset,count(*) total,
           count(*) FILTER (WHERE i->>'error' IS NULL) success,0 AS skipped,
           count(i->>'error') failed,count(*) FILTER (WHERE i->>'error'='no_data') AS empty
           FROM job j CROSS JOIN LATERAL jsonb_array_elements(j.result) i
           WHERE j.id=ANY(%s) AND i ? 'dataset' GROUP BY 1,2""", (list(missing),)
    ):
        job = missing[row["id"]]
        if not job["dataset_progress"]:
            job["dataset_progress"] = []
        job["dataset_progress"].append(row)


def _outcome(progress):
    """以数据集计数，合并同一数据集的当日与历史轮次，空返回与失败分列。"""
    groups = {}
    for row in progress:
        empty = row.get("empty", 0)
        rank = (3 if row["failed"] > empty else 2 if empty else
                0 if row["success"] + row["skipped"] == row["total"] else 1)
        groups[row["dataset"]] = max(groups.get(row["dataset"], 0), rank)
    return {key: list(groups.values()).count(i) for i, key in enumerate(("ok", "pending", "empty", "failed"))}


def _enrich_task(
    row: dict,
    active_job: dict | None,
    latest_job: dict | None,
    now: datetime,
) -> dict:
    config = row["schedule_config"] or {}
    tz_name = row.get("timezone") or DEFAULT_TIMEZONE
    preview_runs: list[str] = []
    try:
        preview_runs = [
            dt.isoformat()
            for dt in next_runs(
                row["schedule_type"], config, after=now, count=3, tz_name=tz_name
            )
        ]
    except ScheduleError:
        preview_runs = []

    return {
        "code": row["code"],
        "name": row["name"],
        "description": row["description"],
        "kind": row["kind"],
        "network": row["network"],
        "enabled": row["enabled"],
        "schedule_type": row["schedule_type"],
        "schedule_config": {
            k: v
            for k, v in config.items()
            if k not in {"scope", "requests_per_minute", "collection"}
        },
        "collection": config.get("collection"),
        "requests_per_minute": config.get("requests_per_minute", 60)
        if row["network"]
        else None,
        "schedule_summary": describe_schedule(row["schedule_type"], config),
        "timezone": tz_name,
        "next_run_at": row["next_run_at"],
        "last_run_at": row["last_run_at"],
        "updated_at": row["updated_at"],
        "next_runs": preview_runs,
        "active_job": _serialize_job_brief(active_job),
        "latest_job": _serialize_job_brief(latest_job),
        "outcome": _outcome((latest_job or {}).get("dataset_progress") or []),
    }


def list_tasks(db: Connection, now: datetime | None = None) -> list[dict]:
    """列出所有计划任务配置，并附带在途任务和最近执行摘要。"""
    current = _to_utc(now or datetime.now(UTC))
    rows = db.execute(
        """SELECT code,name,description,kind,network,enabled,
                  schedule_type,schedule_config,timezone,
                  next_run_at,last_run_at,updated_at
           FROM schedule_task
           ORDER BY array_position(
             ARRAY['realtime','quotes','reference','universe','prices','flows','reports','events','macro','boards','media','funds','cross'],
             code
           )"""
    ).fetchall()
    if not rows:
        return []

    active_rows = db.execute(
        """SELECT DISTINCT ON (schedule_code)
                  id,kind,schedule_code,trigger_type,created,finished_at,state,progress,error
           FROM job
           WHERE schedule_code IS NOT NULL AND state IN ('queued','running')
           ORDER BY schedule_code, id DESC"""
    ).fetchall()
    latest_rows = db.execute(
        """SELECT DISTINCT ON (schedule_code)
                  id,kind,schedule_code,trigger_type,created,finished_at,state,progress,error,dataset_progress
           FROM job
           WHERE schedule_code IS NOT NULL
           ORDER BY schedule_code, id DESC"""
    ).fetchall()

    _legacy_progress(db, latest_rows)
    active_map = {r["schedule_code"]: r for r in active_rows}
    latest_map = {r["schedule_code"]: r for r in latest_rows}
    return [
        _enrich_task(r, active_map.get(r["code"]), latest_map.get(r["code"]), current)
        for r in rows
    ]


def get_task(db: Connection, code: str, now: datetime | None = None) -> dict | None:
    """读取单项计划任务详情及最新运行状态。"""
    current = _to_utc(now or datetime.now(UTC))
    row = db.execute(
        """SELECT code,name,description,kind,network,enabled,
                  schedule_type,schedule_config,timezone,
                  next_run_at,last_run_at,updated_at
           FROM schedule_task WHERE code=%s""",
        (code,),
    ).fetchone()
    if not row:
        return None
    active = db.execute(
        """SELECT id,kind,schedule_code,trigger_type,created,finished_at,state,progress,error
           FROM job
           WHERE schedule_code=%s AND state IN ('queued','running')
           ORDER BY id DESC LIMIT 1""",
        (code,),
    ).fetchone()
    latest = db.execute(
        """SELECT id,kind,schedule_code,trigger_type,created,finished_at,state,progress,error,dataset_progress
           FROM job
           WHERE schedule_code=%s
           ORDER BY id DESC LIMIT 1""",
        (code,),
    ).fetchone()
    _legacy_progress(db, [latest])
    return _enrich_task(row, active, latest, current)


def update_task(
    db: Connection,
    code: str,
    *,
    requests_per_minute: int | None = None,
    collection: Selection | None = None,
    name: str | None = None,
    description: str | None = None,
    enabled: bool | None = None,
    schedule_type: str | None = None,
    schedule_config: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict | None:
    """更新计划任务的名称、说明、启停状态或执行频率，并重算下次触发时间。"""
    existing = db.execute(
        """SELECT code,name,description,kind,network,enabled,
                  schedule_type,schedule_config,timezone,next_run_at
           FROM schedule_task WHERE code=%s FOR UPDATE""",
        (code,),
    ).fetchone()
    if not existing:
        return None

    next_name = existing["name"] if name is None else name.strip()
    if not next_name or len(next_name) > 64:
        raise ScheduleError("invalid_input")
    next_desc = existing["description"] if description is None else description.strip()
    if len(next_desc) > 256:
        raise ScheduleError("invalid_input")

    next_type = existing["schedule_type"] if schedule_type is None else schedule_type
    raw_cfg = (
        existing["schedule_config"] if schedule_config is None else schedule_config
    )
    normalized_cfg = validate_schedule(next_type, raw_cfg)
    # 仅编辑频率时保留分组范围，禁止跨组引用未授权数据集（允许跨组共享如「分钟」）。
    if collection and any(code not in OWNERS[d] for d in collection.datasets):
        raise ScheduleError("invalid_input")
    if (
        collection
        and collection.all_members
        and (
            code != "boards"
            or collection.source not in ("auto", "akshare")
            or not {"行业成员", "概念成员"}.intersection(collection.datasets)
        )
    ):
        raise ScheduleError("invalid_input")
    if collection and code == "quotes":
        if (
            collection.datasets != ["行情快照"]
            or collection.source not in ("auto", "tencent")
            or not collection.exchanges
            or len(set(collection.exchanges)) != len(collection.exchanges)
            or collection.symbols
            or collection.markets
            or collection.targets
        ):
            raise ScheduleError("invalid_input")
    elif collection and code == "universe":
        if (
            not collection.exchanges
            or collection.symbols
            or collection.markets
            or collection.targets
            or collection.source == "csv"
            or "日线" not in collection.datasets
            or len(set(collection.exchanges)) != len(collection.exchanges)
            or any(
                m not in available_markets(collection.source, "日线")
                for m in collection.exchanges
            )
            or any(
                not set(collection.exchanges).intersection(
                    available_markets(collection.source, d)
                )
                for d in collection.datasets
            )
        ):
            raise ScheduleError("invalid_input")
    elif collection and collection.exchanges:
        raise ScheduleError("invalid_input")
    selection = (
        collection.model_dump(
            exclude={"rules", "retries", "retry_delay", "targets", "exchanges", "all_members", "all_boards"}
            - collection.model_fields_set
        )
        if collection
        else existing["schedule_config"].get("collection")
    )
    if selection:
        normalized_cfg["collection"] = selection
    elif enabled:
        raise ScheduleError("invalid_input")

    if existing["network"]:
        normalized_cfg["requests_per_minute"] = requests_per_minute or existing[
            "schedule_config"
        ].get("requests_per_minute", 60)
    elif requests_per_minute is not None:
        raise ScheduleError("invalid_input")

    next_enabled = existing["enabled"] if enabled is None else bool(enabled)
    current = _to_utc(now or datetime.now(UTC))
    tz_name = existing["timezone"] or DEFAULT_TIMEZONE

    schedule_changed = (
        next_type != existing["schedule_type"]
        or normalized_cfg != existing["schedule_config"]
        or (next_enabled and not existing["enabled"])
    )
    if not next_enabled:
        next_run_at = None
    elif schedule_changed or existing["next_run_at"] is None:
        next_run_at = next_runs(
            next_type, normalized_cfg, after=current, count=1, tz_name=tz_name
        )[0]
    else:
        next_run_at = existing["next_run_at"]

    db.execute(
        """UPDATE schedule_task
           SET name=%s, description=%s, enabled=%s,
               schedule_type=%s, schedule_config=%s,
               next_run_at=%s, updated_at=now()
           WHERE code=%s""",
        (
            next_name,
            next_desc,
            next_enabled,
            next_type,
            Jsonb(normalized_cfg),
            next_run_at,
            code,
        ),
    )

    audit(db, f"schedule_updated:{code}")
    return get_task(db, code, now=current)


def list_logs(db: Connection, code: str, limit: int = 30, days: int = 7) -> list[dict] | None:
    """按计划任务编码查询历史执行日志；任务不存在返回 None。"""
    if not db.execute("SELECT 1 FROM schedule_task WHERE code=%s", (code,)).fetchone():
        return None
    capped = max(1, min(limit, 100))
    return db.execute(
        """SELECT id,kind,schedule_code,trigger_type,created,finished_at,
                  state,generation,progress,dataset_progress,result,error
           FROM job
           WHERE schedule_code=%s AND (kind<>'collection' OR %s=0 OR finished_at IS NULL
               OR finished_at>=now()-make_interval(days=>%s))
           ORDER BY id DESC LIMIT %s""",
        (code, days, days, capped),
    ).fetchall()


def stop_active(db: Connection, code: str) -> list[int] | None:
    """停止指定计划任务当前所有排队或运行中的在途执行实例。"""
    if not db.execute("SELECT 1 FROM schedule_task WHERE code=%s", (code,)).fetchone():
        return None
    rows = db.execute(
        """UPDATE job
           SET state='cancelled', lease_until=NULL, finished_at=now()
           WHERE schedule_code=%s AND state IN ('queued','running')
           RETURNING id""",
        (code,),
    ).fetchall()
    if rows:
        audit(db, "job_cancelled")
    return [r["id"] for r in rows]

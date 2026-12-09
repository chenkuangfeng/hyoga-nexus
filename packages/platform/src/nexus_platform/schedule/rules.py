"""Schedule rules, Vixie 5-field cron, active hours and prompt variable rendering.

Rules supported (openspec 2026-12-09-automation-platform):
- ``interval``: every N minutes (N >= ``min_interval_minutes()``, default 5, max 30 days)
- ``daily``: daily wall-clock HH:MM in an IANA time zone
- ``weekly``: one or more weekdays (0=Mon..6=Sun) at HH:MM in an IANA time zone
- ``once``: one-shot RFC 3339 or wall-clock ISO timestamp in an IANA time zone
- ``cron``: strict 5-field Vixie cron (``minute hour dom month dow``) in an IANA time zone

DST semantics (aligned with DeepSeek Harness & DeerFlow):
- Non-existent local wall-clock times (spring-forward gaps) are skipped.
- Ambiguous local wall-clock times (fall-back overlaps) fire once at ``fold=0`` for fixed-time rules.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from nexus_core.deployment import section as config_section

DEFAULT_MIN_INTERVAL_MINUTES = 5
MIN_INTERVAL_MINUTES = DEFAULT_MIN_INTERVAL_MINUTES
MAX_INTERVAL_MINUTES = 30 * 24 * 60
WEEKDAYS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')
_HHMM = re.compile(r'^([01]\d|2[0-3]):([0-5]\d)$')
_HHMM_END = re.compile(r'^(([01]\d|2[0-3]):([0-5]\d)|24:00)$')
_CRON_PART = re.compile(r'^(\*|\d+)(?:-(\d+))?(?:/(\d+))?$')


class ScheduleError(ValueError):
    """An invalid schedule or automation policy. ``code`` is stable and safe to show."""

    def __init__(self, code: str, detail: str = ''):
        super().__init__(code)
        self.code, self.detail = code, detail


def min_interval_minutes() -> int:
    """Configured minimum interval in minutes (``[schedule].min_interval_minutes``, default 5)."""
    try:
        raw = config_section('schedule').get('min_interval_minutes', DEFAULT_MIN_INTERVAL_MINUTES)
    except Exception:
        return DEFAULT_MIN_INTERVAL_MINUTES
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1 or raw > MAX_INTERVAL_MINUTES:
        return DEFAULT_MIN_INTERVAL_MINUTES
    return raw


def zone(name: str) -> ZoneInfo:
    if not isinstance(name, str) or not name.strip():
        raise ScheduleError('schedule_timezone_invalid', 'use an IANA name such as Asia/Shanghai')
    try:
        return ZoneInfo(name.strip())
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ScheduleError('schedule_timezone_invalid', 'use an IANA name such as Asia/Shanghai') from None


def _time(value) -> tuple[int, int]:
    text = str(value or '')
    match = _HHMM.fullmatch(text)
    if not match:
        raise ScheduleError('schedule_invalid', 'time must look like 09:30')
    return int(match.group(1)), int(match.group(2))


def _parse_cron_field(text: str, low: int, high: int, *, field_name: str, is_dow: bool = False) -> tuple[frozenset[int], bool]:
    """Parse one Vixie cron field into (matching values, starts_with_star)."""
    if not text:
        raise ScheduleError('schedule_invalid', f'cron {field_name} is empty')
    star = text.startswith('*')
    values: set[int] = set()
    for part in text.split(','):
        match = _CRON_PART.fullmatch(part)
        if not match:
            raise ScheduleError('schedule_invalid', f'invalid cron {field_name}: {part}')
        first_raw, last_raw, step_raw = match.groups()
        step = int(step_raw) if step_raw is not None else 1
        if step <= 0:
            raise ScheduleError('schedule_invalid', f'cron {field_name} step must be >= 1')
        if first_raw == '*':
            if last_raw is not None:
                raise ScheduleError('schedule_invalid', f'invalid range in cron {field_name}: {part}')
            start, end = low, high
        else:
            start = int(first_raw)
            end = int(last_raw) if last_raw is not None else (high if step_raw is not None else start)
            if start < low or end > high or start > end:
                raise ScheduleError('schedule_invalid', f'cron {field_name} out of range ({low}-{high}): {part}')
        for val in range(start, end + 1, step):
            values.add(0 if (is_dow and val == 7) else val)
    if not values:
        raise ScheduleError('schedule_invalid', f'cron {field_name} matches no values')
    return frozenset(values), star


@dataclass(frozen=True)
class _ParsedCron:
    minutes: frozenset[int]
    hours: frozenset[int]
    doms: frozenset[int]
    months: frozenset[int]
    dows: frozenset[int]  # 0=Sun, 1=Mon, ..., 6=Sat (Vixie)
    dom_star: bool
    dow_star: bool
    fixed_time: bool

    def matches_date(self, year: int, month: int, day: int) -> bool:
        if month not in self.months:
            return False
        # Python weekday: Mon=0..Sun=6 -> Vixie dow: Sun=0, Mon=1..Sat=6
        vixie_dow = (datetime(year, month, day).weekday() + 1) % 7
        dom_match = day in self.doms
        dow_match = vixie_dow in self.dows
        if self.dom_star or self.dow_star:
            return dom_match and dow_match
        return dom_match or dow_match


def _parse_cron_expr(expr: str) -> _ParsedCron:
    if not isinstance(expr, str):
        raise ScheduleError('schedule_invalid', 'cron expression must be a string')
    parts = expr.strip().split()
    if len(parts) != 5:
        raise ScheduleError('schedule_invalid', 'cron expression must have exactly 5 fields: minute hour dom month dow')
    minutes, _ = _parse_cron_field(parts[0], 0, 59, field_name='minute')
    hours, _ = _parse_cron_field(parts[1], 0, 23, field_name='hour')
    doms, dom_star = _parse_cron_field(parts[2], 1, 31, field_name='day-of-month')
    months, _ = _parse_cron_field(parts[3], 1, 12, field_name='month')
    dows, dow_star = _parse_cron_field(parts[4], 0, 7, field_name='day-of-week', is_dow=True)
    fixed_time = len(minutes) == 1 and len(hours) == 1 and not any(ch in parts[0] + parts[1] for ch in '*/-,')
    return _ParsedCron(minutes, hours, doms, months, dows, dom_star, dow_star, fixed_time)


def _local_instant(year: int, month: int, day: int, hour: int, minute: int, tz: ZoneInfo, *, fold: int = 0) -> datetime | None:
    """Resolve a local wall-clock time to UTC, returning None if it falls in a DST gap."""
    candidate = datetime(year, month, day, hour, minute, tzinfo=tz, fold=fold)
    utc = candidate.astimezone(timezone.utc)
    roundtrip = utc.astimezone(tz)
    if (roundtrip.year, roundtrip.month, roundtrip.day, roundtrip.hour, roundtrip.minute) != (year, month, day, hour, minute):
        return None
    if roundtrip.fold != fold:
        return None
    return utc


@dataclass(frozen=True)
class Rule:
    kind: str
    every_minutes: int = 0
    hour: int = 0
    minute: int = 0
    weekday: int = 0
    weekdays: tuple[int, ...] = ()
    at: str = ''
    expr: str = ''

    def as_dict(self) -> dict:
        if self.kind == 'interval':
            return {'kind': 'interval', 'every_minutes': self.every_minutes}
        if self.kind == 'daily':
            return {'kind': 'daily', 'at': f'{self.hour:02d}:{self.minute:02d}'}
        if self.kind == 'weekly':
            days = self.weekdays or (self.weekday,)
            at = f'{self.hour:02d}:{self.minute:02d}'
            if len(days) == 1:
                return {'kind': 'weekly', 'weekday': days[0], 'at': at}
            return {'kind': 'weekly', 'weekdays': list(days), 'at': at}
        if self.kind == 'once':
            return {'kind': 'once', 'at': self.at}
        return {'kind': 'cron', 'expr': self.expr}

    def describe(self) -> str:
        if self.kind == 'interval':
            return f'every {self.every_minutes} minutes'
        if self.kind == 'daily':
            return f'every day at {self.hour:02d}:{self.minute:02d}'
        if self.kind == 'weekly':
            days = self.weekdays or (self.weekday,)
            names = ', '.join(WEEKDAYS[d] for d in days)
            return f'every {names} at {self.hour:02d}:{self.minute:02d}'
        if self.kind == 'once':
            return f'once at {self.at}'
        return f'cron {self.expr}'


def _parse_once_timestamp(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ScheduleError('schedule_invalid', 'once schedule requires an ISO timestamp in at')
    text = raw.strip()
    normalized = f'{text[:-1]}+00:00' if text.endswith('Z') else text
    try:
        datetime.fromisoformat(normalized)
    except ValueError:
        raise ScheduleError('schedule_invalid', 'once timestamp must be ISO 8601 (e.g. 2026-12-10T09:30:00Z)') from None
    return text


def parse(data, *, min_minutes: int | None = None) -> Rule:
    """Validate a rule dict. Raises ``ScheduleError``."""
    if not isinstance(data, dict):
        raise ScheduleError('schedule_invalid', 'the schedule must be an object')
    floor = min_interval_minutes() if min_minutes is None else min_minutes
    kind = data.get('kind')
    if kind == 'interval':
        minutes = data.get('every_minutes')
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not floor <= minutes <= MAX_INTERVAL_MINUTES:
            raise ScheduleError('schedule_interval_invalid', f'every_minutes must be {floor}-{MAX_INTERVAL_MINUTES}')
        return Rule('interval', every_minutes=minutes)
    if kind == 'daily':
        hour, minute = _time(data.get('at'))
        return Rule('daily', hour=hour, minute=minute)
    if kind == 'weekly':
        raw_days = data.get('weekdays')
        if raw_days is not None:
            if not isinstance(raw_days, list) or not raw_days:
                raise ScheduleError('schedule_invalid', 'weekdays must be a non-empty list of 0 (Monday) to 6 (Sunday)')
            days: list[int] = []
            for item in raw_days:
                if isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= 6:
                    raise ScheduleError('schedule_invalid', 'weekday is 0 (Monday) to 6 (Sunday)')
                if item not in days:
                    days.append(item)
            days.sort()
        else:
            day = data.get('weekday')
            if isinstance(day, bool) or not isinstance(day, int) or not 0 <= day <= 6:
                raise ScheduleError('schedule_invalid', 'weekday is 0 (Monday) to 6 (Sunday)')
            days = [day]
        hour, minute = _time(data.get('at'))
        return Rule('weekly', hour=hour, minute=minute, weekday=days[0], weekdays=tuple(days))
    if kind == 'once':
        return Rule('once', at=_parse_once_timestamp(data.get('at')))
    if kind == 'cron':
        expr = ' '.join(str(data.get('expr') or '').split())
        _parse_cron_expr(expr)
        rule = Rule('cron', expr=expr)
        validate_cron_cadence(rule, timezone.utc, min_minutes=floor)
        return rule
    raise ScheduleError('schedule_invalid', 'kind must be interval, daily, weekly, once or cron')


def validate_cron_cadence(rule: Rule, tz: ZoneInfo | timezone, *, min_minutes: int | None = None) -> None:
    """Reject cron expressions whose consecutive occurrences are closer than ``min_minutes``."""
    if rule.kind != 'cron':
        return
    floor = min_interval_minutes() if min_minutes is None else min_minutes
    cursor = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    zone_info = tz if isinstance(tz, ZoneInfo) else ZoneInfo('UTC')
    prev: datetime | None = None
    for _ in range(6):
        nxt = next_after(rule, zone_info, cursor)
        if nxt is None:
            break
        if prev is not None and (nxt - prev).total_seconds() < floor * 60:
            raise ScheduleError('schedule_interval_invalid', f'cron expression fires more often than every {floor} minutes')
        prev = nxt
        cursor = nxt


def _next_cron(parsed: _ParsedCron, tz: ZoneInfo, after_utc: datetime) -> datetime | None:
    """Find the first UTC instant strictly after ``after_utc`` matching a 5-field Vixie cron."""
    local_start = after_utc.astimezone(tz)
    base_date = local_start.date()
    hours_sorted = sorted(parsed.hours)
    minutes_sorted = sorted(parsed.minutes)
    # Search up to 4 years + 2 days (covers Feb 29 leap year schedules).
    for day_offset in range(0, 366 * 4 + 3):
        day = base_date + timedelta(days=day_offset)
        if not parsed.matches_date(day.year, day.month, day.day):
            continue
        for hour in hours_sorted:
            if day_offset == 0 and hour < local_start.hour:
                continue
            for minute in minutes_sorted:
                folds = (0,) if parsed.fixed_time else (0, 1)
                for fold in folds:
                    instant = _local_instant(day.year, day.month, day.day, hour, minute, tz, fold=fold)
                    if instant is not None and instant > after_utc:
                        return instant
    return None


def next_after(rule: Rule, tz: ZoneInfo, after: datetime) -> datetime | None:
    """First fire time strictly after ``after`` as an aware UTC datetime, or ``None`` if elapsed (``once``)."""
    after = after.astimezone(timezone.utc) if after.tzinfo else after.replace(tzinfo=timezone.utc)
    if rule.kind == 'interval':
        return after + timedelta(minutes=rule.every_minutes)
    if rule.kind == 'once':
        text = f'{rule.at[:-1]}+00:00' if rule.at.endswith('Z') else rule.at
        parsed_dt = datetime.fromisoformat(text)
        if parsed_dt.tzinfo is None:
            resolved = _local_instant(parsed_dt.year, parsed_dt.month, parsed_dt.day, parsed_dt.hour, parsed_dt.minute, tz, fold=0)
            if resolved is None:
                raise ScheduleError('schedule_invalid', 'once timestamp falls inside a DST gap')
            target = resolved.replace(second=parsed_dt.second, microsecond=parsed_dt.microsecond)
        else:
            target = parsed_dt.astimezone(timezone.utc)
        return target if target > after else None
    if rule.kind == 'cron':
        parsed = _parse_cron_expr(rule.expr)
        found = _next_cron(parsed, tz, after)
        if found is None:
            raise ScheduleError('schedule_invalid', 'cron expression produces no future time')
        return found
    # daily / weekly (fixed local wall-clock time; skip DST gaps, fold=0 on overlap)
    local = after.astimezone(tz)
    allowed_days = set(rule.weekdays or (rule.weekday,))
    for offset in range(15):
        day = local.date() + timedelta(days=offset)
        if rule.kind == 'weekly' and day.weekday() not in allowed_days:
            continue
        instant = _local_instant(day.year, day.month, day.day, rule.hour, rule.minute, tz, fold=0)
        if instant is not None and instant > after:
            return instant
    raise ScheduleError('schedule_invalid', 'no next time found')


def estimate_period_seconds(rule: Rule, tz: ZoneInfo, now: datetime) -> float:
    """Approximate period in seconds for misfire grace window calculation."""
    if rule.kind == 'interval':
        return float(rule.every_minutes * 60)
    if rule.kind == 'daily':
        return 86400.0
    if rule.kind == 'weekly':
        days = rule.weekdays or (rule.weekday,)
        return 86400.0 * 7 / max(1, len(days))
    if rule.kind == 'once':
        return 24 * 3600.0
    first = next_after(rule, tz, now)
    if first is None:
        return 3600.0
    second = next_after(rule, tz, first)
    if second is None:
        return 3600.0
    return max(60.0, (second - first).total_seconds())


def misfire_grace_seconds(rule: Rule, tz: ZoneInfo, now: datetime) -> float:
    """Grace window before a late occurrence is treated as a misfire (Hermes/Octop bounds)."""
    if rule.kind == 'once':
        return 24 * 3600.0
    period = estimate_period_seconds(rule, tz, now)
    return max(120.0, min(period / 2.0, 3600.0))


# ---------------------------------------------------------------- active hours (OpenClaw pattern)

def parse_active_hours(data: object) -> dict | None:
    """Validate optional ``active_hours`` config: ``{start, end, timezone?, policy?}``."""
    if data is None or data == {}:
        return None
    if not isinstance(data, dict):
        raise ScheduleError('schedule_active_hours_invalid', 'active_hours must be an object')
    start = str(data.get('start') or '').strip()
    end = str(data.get('end') or '').strip()
    if not _HHMM.fullmatch(start) or not _HHMM_END.fullmatch(end):
        raise ScheduleError('schedule_active_hours_invalid', 'start/end must be HH:MM (end may be 24:00)')
    if start == end:
        raise ScheduleError('schedule_active_hours_invalid', 'start and end must differ')
    tz_name = str(data.get('timezone') or '').strip()
    if tz_name:
        zone(tz_name)
    policy = str(data.get('policy') or 'defer_notify').strip()
    if policy not in ('skip_run', 'defer_notify'):
        raise ScheduleError('schedule_active_hours_invalid', 'policy must be skip_run or defer_notify')
    result = {'start': start, 'end': end, 'policy': policy}
    if tz_name:
        result['timezone'] = tz_name
    return result


def _hm_minutes(text: str) -> int:
    if text == '24:00':
        return 24 * 60
    h, m = text.split(':')
    return int(h) * 60 + int(m)


def is_within_active_hours(active_hours: dict | None, moment: datetime, default_timezone: str = 'UTC') -> bool:
    """Whether ``moment`` falls inside ``active_hours`` (supports overnight windows)."""
    if not active_hours:
        return True
    tz = zone(active_hours.get('timezone') or default_timezone or 'UTC')
    aware = moment.astimezone(timezone.utc) if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    local = aware.astimezone(tz)
    minute = local.hour * 60 + local.minute
    start = _hm_minutes(active_hours['start'])
    end = _hm_minutes(active_hours['end'])
    if start == end:
        return False
    return (start <= minute < end) if end > start else (minute >= start or minute < end)


def next_active_window_start(active_hours: dict | None, moment: datetime, default_timezone: str = 'UTC') -> datetime:
    """Earliest UTC instant >= ``moment`` that lies inside ``active_hours``."""
    aware = moment.astimezone(timezone.utc) if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    if not active_hours or is_within_active_hours(active_hours, aware, default_timezone):
        return aware
    tz = zone(active_hours.get('timezone') or default_timezone or 'UTC')
    local = aware.astimezone(tz)
    start_h, start_m = (int(p) for p in active_hours['start'].split(':'))
    for offset in range(3):
        day = local.date() + timedelta(days=offset)
        instant = _local_instant(day.year, day.month, day.day, start_h, start_m, tz, fold=0)
        if instant is not None and instant >= aware:
            return instant
    return aware + timedelta(hours=1)


# ---------------------------------------------------------------- prompt variable rendering

def render_prompt(
    template: str,
    *,
    now: datetime,
    timezone_name: str,
    automation_name: str,
    run_id: str,
    last_run_at: datetime | None = None,
    last_success_at: datetime | None = None,
    event_payload: str | None = None,
) -> str:
    """Plain-text variable substitution (no expression evaluation)."""
    tz = zone(timezone_name or 'UTC')

    def fmt(value: datetime | None) -> str:
        if value is None:
            return '首次运行（无历史记录）'
        aware = value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return aware.astimezone(tz).strftime('%Y-%m-%d %H:%M:%S %Z')

    replacements = {
        '{{now}}': fmt(now),
        '{{last_run_at}}': fmt(last_run_at),
        '{{last_success_at}}': fmt(last_success_at),
        '{{run_id}}': run_id,
        '{{automation_name}}': automation_name,
    }
    if event_payload is not None:
        replacements['{{event_payload}}'] = event_payload
    result = template
    for key, value in replacements.items():
        if key in result:
            result = result.replace(key, value)
    return result

"""统一手动采集范围与断点。恢复只复用同一批次仍有授权的执行单元。"""

from datetime import timedelta
from typing import Annotated, Literal

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from .public import RANGED
from .public_catalog import DATASETS
from .tables import strategy_of

RevisionDays = Annotated[int, Field(strict=True, ge=0, le=366)]


class Operation(BaseModel, extra="forbid"):
    """未选数据集表示全部已授权项目，强制刷新必须显式选择。"""

    mode: Literal["incremental", "history", "resume", "force"]
    datasets: list[str] = Field(default_factory=list, max_length=256)
    revisions: dict[str, RevisionDays] = Field(default_factory=dict)


def replayable(ds):
    """快照、字典和无时间参数的 SDK 对象无法重放历史。"""
    if ds in DATASETS:
        return ds in RANGED or DATASETS[ds].scope in ("quarter", "fund")
    return strategy_of(ds) not in ("daily_latest", "master_upsert") and ds != "六类池"


def scope(db, code, parts, op):
    """只恢复最近一次计划派发中尚未完成的子任务，禁止回退到更早的取消记录。"""
    allowed = {d for group in parts.values() for d in group}
    selected = set(op.datasets) or allowed
    if (
        selected - allowed
        or set(op.revisions) - selected
        or op.mode == "force"
        and not op.datasets
        or op.mode != "incremental"
        and op.revisions
    ):
        raise HTTPException(422, "invalid_input")
    previous = {}
    if op.mode == "resume":
        if op.datasets:
            raise HTTPException(422, "invalid_input")
        rows = db.execute(
            """WITH latest AS (
                SELECT left(request_key,-length(schedule_code)-1) AS batch FROM job
                WHERE payload->>'plan_code'=%s ORDER BY id DESC LIMIT 1)
            SELECT j.id,j.schedule_code,j.payload,j.completed_units,j.trigger_type
            FROM job j,latest WHERE j.payload->>'plan_code'=%s
            AND j.request_key=latest.batch||':'||j.schedule_code
            AND (j.state='cancelled' OR j.error='lease_exhausted')""",
            (code, code),
        ).fetchall()
        previous = {r["schedule_code"]: r for r in rows}
        if not previous:
            raise HTTPException(409, "no_checkpoint")
        parts = {k: r["payload"]["selection"]["datasets"] for k, r in previous.items()}
        if any(d not in allowed for group in parts.values() for d in group):
            raise HTTPException(409, "scope_changed")
    elif op.mode == "history":
        selected = {d for d in selected if replayable(d)}
        if not selected:
            raise HTTPException(409, "no_history")
    return {
        k: group for k, v in parts.items() if (group := [d for d in v if d in selected])
    }, previous


def restore(db, job, old):
    """先按现有授权入队，目标和配置一致才恢复原截止日及已完成前缀。"""
    fresh = db.execute("SELECT payload FROM job WHERE id=%s", (job,)).fetchone()[
        "payload"
    ]
    payload = old["payload"]
    for key in (
        "rate",
        "selection",
        "authorization",
        "resolved",
        "market_symbols",
        "watchlist_symbols",
        "member_targets",
    ):
        if payload.get(key) != fresh.get(key):
            raise HTTPException(409, "scope_changed")
    payload["resume_from"] = old["id"]
    payload["checkpoint"] = max(old["completed_units"], payload.get("checkpoint", 0))
    payload["scheduled_resume"] = old["trigger_type"] == "scheduled" or payload.get(
        "scheduled_resume", False
    )
    if fresh.get("directory_job"):
        payload["directory_job"] = fresh["directory_job"]
    db.execute("UPDATE job SET payload=%s WHERE id=%s", (Jsonb(payload), job))


def windows(mode, start, end, earliest, latest, revision=0):
    """无水位首次建档。后续只扩展尾端，补齐时另取首端缺口。"""
    if not earliest or not latest:
        return [(start, end)] if start <= end else []
    ranges = []
    if mode == "history" and start < earliest:
        ranges.append((start, min(end, earliest - timedelta(days=1))))
    lo = max(start, latest + timedelta(days=1 - revision))
    if lo <= end:
        ranges.append((lo, end))
    return ranges


def missing(db, dataset, market, symbols, start, end):
    """仅对成功的请求段求差。升级前没有区间并集的水位继续按首尾边界解释。"""
    rows = db.execute(
        """SELECT symbol, datemultirange(daterange(%s,%s,'[]')) -
             coalesce(covered_dates,datemultirange(daterange(earliest_date,latest_date,'[]'))) AS gaps
           FROM sync_cursor WHERE dataset=%s AND market=%s AND symbol=ANY(%s)
             AND earliest_date IS NOT NULL AND latest_date IS NOT NULL""",
        (start, end, dataset, market, symbols or [""]),
    )
    return {
        r["symbol"]: [
            (span.lower, span.upper - timedelta(days=1)) for span in r["gaps"]
        ]
        for r in rows
    }

"""统一手动采集范围与断点。恢复只复用同一批次仍有授权的执行单元。"""

import json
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
                SELECT regexp_replace(request_key, ':[^:]+$', '') AS batch FROM job
                WHERE payload->>'plan_code'=%s ORDER BY id DESC LIMIT 1)
            SELECT j.id,j.schedule_code,j.payload,j.completed_units,j.trigger_type
            FROM job j,latest WHERE j.payload->>'plan_code'=%s
            AND regexp_replace(j.request_key, ':[^:]+$', '')=latest.batch
            AND (j.state='cancelled' OR j.error='lease_exhausted')""",
            (code, code),
        ).fetchall()
        previous = {r["id"]: r for r in rows}
        if not previous:
            raise HTTPException(409, "no_checkpoint")
        parts = {}
        for r in rows:
            parts.setdefault(r["schedule_code"], []).extend(r["payload"]["selection"]["datasets"])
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


def reusable(dataset):
    """只复用有稳定历史范围的项目，盘中、派生和无历史接口仍检查最新输入。"""
    return replayable(dataset) and dataset not in {
        "分钟", "港股分钟", "逐笔成交", "技术指标", "筹码分布",
    }


def interrupted(db, code, payload):
    """仅继承同一执行器最近一次中断的已完成项，授权、日期和冻结顺序必须一致。"""
    if (payload.get("operation") != "history" or payload.get("selection", {}).get("source") == "csv"
            or any(k in payload for k in ("directory_job", "repair", "repairs", "retry", "snapshot"))):
        return None, 0
    old = db.execute(
        """SELECT id,payload,state,error,completed_units,dataset_progress FROM job
           WHERE schedule_code=%s AND payload->>'plan_code' IS NOT DISTINCT FROM %s::text
           AND payload->>'unit_dataset' IS NOT DISTINCT FROM %s::text
           ORDER BY id DESC LIMIT 1""",
        (code, payload.get("plan_code"), payload.get("unit_dataset")),
    ).fetchone()
    if not old or (old["state"] != "cancelled" and old["error"] != "lease_exhausted"):
        return None, 0
    # 新建文件会改变无基线股票的排序，必须连同旧进度一起复用原排序。
    ignored = {"daily_first", "resume_status", "auto_resume"}
    prior = old["payload"]
    if {k: v for k, v in prior.items() if k not in ignored} != {
        k: v for k, v in json.loads(json.dumps(payload)).items() if k not in ignored
    }:
        return None, 0
    rows = []
    done = total = 0
    for row in old["dataset_progress"] or []:
        ds = row["dataset"]
        spans = []
        if reusable(ds):
            spans = row.get("completed_spans")
            # 连续前缀比限频快照更新更及时。旧版本仅提供前缀。
            prefix = min(row["total"], max(0, old["completed_units"] - total))
            spans = [[max(lo, prefix), hi] for lo, hi in spans or [] if hi > prefix]
            if prefix:
                spans.insert(0, [0, prefix])
        count = sum(hi - lo for lo, hi in spans)
        rows.append({
            "dataset": ds, "phase": row.get("phase"), "unit": row["unit"], "total": row["total"],
            "skipped": count, "restored": count, "completed_spans": spans,
            "failed": 0, "success": 0, "seconds": 0, "issues": [],
        })
        done += count
        total += row["total"]
    if not done:
        return None, 0
    payload["auto_resume"] = old["id"]
    payload.pop("daily_first", None)
    if "daily_first" in prior:
        payload["daily_first"] = prior["daily_first"]
    return rows, 10 + int(85 * done / total)

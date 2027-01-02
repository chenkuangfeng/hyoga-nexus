"""本地质量检查的独立时钟。managed 保持 false，避免进入采集派发流程。"""

from datetime import UTC, datetime
from typing import Literal

from fastapi import FastAPI, HTTPException
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from .. import schedules
from ..config import Settings
from ..service import audit
from . import quality


class Timing(BaseModel, extra="forbid"):
    """仅接受时钟参数，不接受采集授权或待检查的证券。"""

    revision: int = Field(ge=0)
    enabled: bool
    schedule_type: Literal["daily", "interval", "cron"]
    config: dict


def register(app: FastAPI, authenticated) -> None:
    """读取和保存唯一的质量计划，首次保存前默认仅手动。"""

    @app.get("/api/v1/monitor/schedule")
    def read(db: Connection = authenticated):
        return db.execute(
            """SELECT enabled,schedule_type,config,revision,next_run_at,last_run_at
               FROM collection_plan WHERE code='quality'"""
        ).fetchone() or {
            "enabled": False,
            "schedule_type": "daily",
            "config": {"time": "02:00"},
            "revision": 0,
            "next_run_at": None,
            "last_run_at": None,
        }

    @app.put("/api/v1/monitor/schedule")
    def save(data: Timing, db: Connection = authenticated):
        try:
            config = schedules.validate_schedule(data.schedule_type, data.config)
            due = (
                schedules.next_runs(
                    data.schedule_type, config, datetime.now(UTC), count=1
                )[0]
                if data.enabled
                else None
            )
        except schedules.ScheduleError as exc:
            raise HTTPException(422, "invalid_schedule") from exc
        db.execute(
            """INSERT INTO collection_plan(code,schedule_type,config)
               VALUES ('quality','daily','{}') ON CONFLICT DO NOTHING"""
        )
        if not db.execute(
            """UPDATE collection_plan SET enabled=%s,schedule_type=%s,config=%s,
               next_run_at=%s,revision=revision+1 WHERE code='quality' AND revision=%s""",
            (data.enabled, data.schedule_type, Jsonb(config), due, data.revision),
        ).rowcount:
            raise HTTPException(409, "scope_changed")
        audit(db, "quality.schedule")
        return read(db)


def tick(cfg: Settings, now: datetime | None = None) -> None:
    """每个到期时点仅领取一次。停机期间错过多次时合并一次，扫描前释放行锁。"""
    current = now or datetime.now(UTC)
    with cfg.db() as db:
        row = db.execute(
            """SELECT schedule_type,config FROM collection_plan
               WHERE code='quality' AND enabled AND next_run_at<=%s
               FOR UPDATE SKIP LOCKED""",
            (current,),
        ).fetchone()
        if not row:
            return
        due = schedules.next_runs(
            row["schedule_type"], row["config"], current, count=1
        )[0]
        db.execute(
            """UPDATE collection_plan SET last_run_at=%s,next_run_at=%s
               WHERE code='quality'""",
            (current, due),
        )
    quality.scan(cfg, True)

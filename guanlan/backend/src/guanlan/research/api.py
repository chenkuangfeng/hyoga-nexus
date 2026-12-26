"""研究订阅仅接受工作台会话，探针令牌不能变更需求或读取证据。"""

import csv
import io
from datetime import datetime

from fastapi import APIRouter, HTTPException, Response
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..collection.catalog import FEEDS, PUBLIC
from ..market.windows import ZONE
from ..service import audit
from . import cache, evidence, planner, probes, quality
from .models import PRIVATE, Demand, Options


class Extension(BaseModel, extra="forbid"):
    days: int = Field(ge=1, le=365)


def router(cfg, authenticated):
    """共享工作台身份、写请求校验和事务范围。"""
    api = APIRouter(prefix="/api/v1/research")

    @api.get("")
    def dashboard(db: Connection = authenticated):
        view = planner.plan(db, cfg)
        view["datasets"] = PRIVATE
        view["public"] = sorted(PUBLIC)
        view["providers"] = list(FEEDS)
        view["jobs"] = (
            db.execute("""SELECT id,state,progress,error,result,created,finished_at,
                 payload->'research'->>'key' AS target FROM job WHERE payload ? 'research'
                 ORDER BY id DESC LIMIT 100""").fetchall()
        )
        view["snapshots"] = db.execute(
            "SELECT id,created_at,query FROM research_snapshot ORDER BY id DESC LIMIT 50"
        ).fetchall()
        view["health"] = health(db)
        view["cache"] = cache.summary(db)
        return view

    @api.post("/probe/{provider}")
    def probe(provider: str, db: Connection = authenticated):
        audit(db, "research_probe")
        return probes.probe(db, provider)

    @api.post("/prune")
    def prune(db: Connection = authenticated):
        audit(db, "research_cache_pruned")
        return {"removed": cache.prune(db)}

    @api.post("/preview")
    def preview(data: Demand, db: Connection = authenticated):
        return planner.plan(db, cfg, preview=data)

    @api.put("/options")
    def configure(data: Options, db: Connection = authenticated):
        planner.control(db, lock=True)
        db.execute(
            "UPDATE research_control SET options=%s", (Jsonb(data.model_dump()),)
        )
        planner.changed(db)
        audit(db, "research_options")
        return {"ok": True}

    @api.post("/demands")
    def create(data: Demand, db: Connection = authenticated):
        if data.end and data.end > datetime.now(ZONE).date():
            raise HTTPException(422, "invalid_input")
        planner.control(db, lock=True)
        result = db.execute(
            """INSERT INTO research_demand(spec,expires_at)
             VALUES (%s,CASE WHEN %s THEN now()+make_interval(days=>%s) END) RETURNING id""",
            (Jsonb(data.model_dump(mode="json")), data.tier == "temporary", data.ttl),
        ).fetchone()
        planner.changed(db)
        audit(db, "research_authorized")
        return result

    @api.delete("/demands/{identifier}")
    def revoke(identifier: int, db: Connection = authenticated):
        planner.control(db, lock=True)
        if not db.execute(
            "UPDATE research_demand SET revoked_at=now() WHERE id=%s AND revoked_at IS NULL",
            (identifier,),
        ).rowcount:
            raise HTTPException(404, "not_found")
        planner.changed(db)
        audit(db, "research_revoked")
        return {"ok": True}

    @api.post("/demands/{identifier}/extend")
    def extend(identifier: int, data: Extension, db: Connection = authenticated):
        planner.control(db, lock=True)
        if not db.execute(
            """UPDATE research_demand SET expires_at=expires_at+make_interval(days=>%s)
               WHERE id=%s AND expires_at>now() AND revoked_at IS NULL""",
            (data.days, identifier),
        ).rowcount:
            raise HTTPException(409, "scope_changed")
        planner.changed(db)
        audit(db, "research_extended")
        return {"ok": True}

    @api.post("/run")
    def run(db: Connection = authenticated):
        audit(db, "research_dispatch")
        return planner.plan(db, cfg, submit=True)

    @api.post("/snapshots")
    def freeze(q: evidence.Query, db: Connection = authenticated):
        audit(db, "research_snapshot")
        return evidence.freeze(db, q)

    @api.get("/snapshots/{identifier}")
    def read(identifier: int, db: Connection = authenticated):
        return evidence.read(db, identifier)

    @api.get("/quality.csv")
    def quality_export(db: Connection = authenticated):
        return Response(
            quality.export(db),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=quality.csv"},
        )

    @api.get("/members.csv")
    def export(db: Connection = authenticated):
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["symbol", "tier", "name"])
        for (
            row
        ) in db.execute("""SELECT spec FROM research_demand WHERE revoked_at IS NULL
                        AND (expires_at IS NULL OR expires_at>now()) ORDER BY id"""):
            spec = row["spec"]
            name = spec["name"]
            if name.lstrip().startswith(("=", "+", "-", "@")):
                name = "'" + name
            for symbol in spec["symbols"] or planner.members(
                db, spec["group"], datetime.now(ZONE).date()
            ):
                writer.writerow([symbol, spec["tier"], name])
        return Response(
            "\ufeff" + out.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=members.csv"},
        )

    return api


def health(db):
    """按供应商合并共享冷却和近期实际请求，未尝试不能算通过。"""
    status = {name: {"attempts": 0, "failed": 0, "last": None} for name in FEEDS}
    for job in db.execute(
        "SELECT finished_at,result FROM job WHERE finished_at IS NOT NULL ORDER BY finished_at DESC LIMIT 100"
    ):
        for item in reversed(job["result"] or []):
            for attempt in reversed(item.get("attempts", [])):
                key = attempt["provider"]
                row = status.get("tencent" if key == "tencent_web" else key)
                if row is not None:
                    row["attempts"] += 1
                    row["failed"] += int(bool(attempt.get("error")))
                    if not row["last"]:
                        row["last"] = {
                            "at": job["finished_at"],
                            "error": attempt.get("error"),
                        }
    for item in db.execute("SELECT * FROM source_cooldown WHERE retry_at>now()"):
        if item["vendor"] in status:
            status[item["vendor"]]["retry_at"] = item["retry_at"]
    for item in db.execute("SELECT * FROM research_probe"):
        if item["provider"] in status:
            status[item["provider"]]["probe"] = {
                **item["result"],
                "at": item["checked_at"],
            }
    return status

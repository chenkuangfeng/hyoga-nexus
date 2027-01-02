"""六个采集时钟共用原来的采集执行器与逐数据集访问范围。"""

from datetime import datetime
from typing import Literal

from fastapi import Header, HTTPException
from psycopg.errors import UndefinedColumn, UndefinedTable
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from .. import schedules
from ..market.windows import ZONE
from ..service import audit
from . import engine, modes, pools
from .catalog import GROUPS, OWNER, Selection, supported
from .cursors import POLICY
from .tables import table_name

NAMES = {
    "base": "基础数据",
    "live": "实时行情",
    "close": "收盘行情",
    "capital": "资金流向与市场情绪",
    "finance": "财务与公司事件",
    "other": "宏观与其他市场",
}
DEFAULT = {
    "reference": "base",
    "quotes": "live",
    "realtime": "live",
    "universe": "close",
    "prices": "close",
    "boards": "close",
    "flows": "capital",
    "reports": "finance",
    "events": "finance",
    "media": "finance",
    "macro": "other",
    "cross": "other",
    "funds": "other",
}
MOVES = {
    "base": "同花顺行业成员 同花顺概念成员 同花顺个股行业 同花顺个股概念 指数成分权重 中证调样公告",
    "live": "分钟 港股分钟",
    "close": "交易状态 估值 指数估值 筹码分布",
    "capital": "个股投票 机构参与度",
}
DESTINATION = {name: code for code, names in MOVES.items() for name in names.split()}


def category(owner, ds):
    """全市场行情按同一个收盘批次更新，避免破坏状态、增量和复权的顺序。"""
    return (
        DEFAULT[owner] if owner == "universe" else DESTINATION.get(ds, DEFAULT[owner])
    )


def members(code):
    """目录按原执行器分片，每个执行器的数据集仅归属于一个时钟。"""
    return {
        o: ds
        for o, names in GROUPS.items()
        if (ds := [d for d in names.split() if category(o, d) == code])
    }


class Change(BaseModel, extra="forbid"):
    """parts 仅含本计划的选择。省略时仅修改时钟，不改数据授权。"""

    revision: int
    enabled: bool
    schedule_type: Literal["daily", "interval", "cron"]
    config: dict
    parts: dict[str, Selection] | None = None
    revisions: dict[str, modes.RevisionDays] | None = None
    refresh_minutes: dict[str, int] | None = Field(default=None, strict=True)
    rate: int | None = Field(default=None, ge=6, le=200)


def apply_parts(db, code, data):
    """分片合并保留同执行器中属于其他计划的项目及原来源和窗口。"""
    allowed = members(code)
    datasets = [ds for part in data.parts.values() for ds in part.datasets]
    if len(datasets) != len(set(datasets)):
        raise ValueError("invalid_input")
    if set(data.parts) - set(allowed):
        raise ValueError("invalid_input")
    rows = db.execute(
        """SELECT code,schedule_config FROM schedule_task
        WHERE code=ANY(%s) ORDER BY code FOR UPDATE""",
        (list(allowed),),
    ).fetchall()
    for row in rows:
        owner = row["code"]
        cfg = row["schedule_config"]
        old = cfg.get("collection") or {}
        incoming = data.parts.get(owner)
        keep = [ds for ds in old.get("datasets", []) if ds not in allowed[owner]]
        if not incoming and len(keep) == len(old.get("datasets", [])):
            continue
        if incoming and not set(incoming.datasets) <= set(allowed[owner]):
            raise ValueError("invalid_input")
        if db.execute(
            """SELECT 1 FROM job WHERE schedule_code=%s AND state IN ('queued','running')
               AND (NOT payload ? 'unit_dataset' OR payload->>'plan_code'=%s)""",
            (owner, code),
        ).fetchone():
            raise HTTPException(409, "busy_or_empty")
        other_active = db.execute(
            """SELECT payload FROM job WHERE schedule_code=%s AND state IN ('queued','running')
               AND payload ? 'unit_dataset'""", (owner,),
        ).fetchall()
        if not incoming and not keep:
            db.execute(
                """UPDATE schedule_task SET enabled=false,next_run_at=NULL,
                schedule_config=schedule_config-'collection',updated_at=now() WHERE code=%s""",
                (owner,),
            )
            continue
        part = incoming.model_dump(exclude_unset=True) if incoming else {}
        if keep:
            if incoming and any(
                old.get(k, []) != part.get(k, []) for k in ("symbols", "markets")
            ):
                raise ValueError("invalid_input")
            if (
                incoming
                and "csv" in (old["source"], incoming.source)
                and old["source"] != incoming.source
            ):
                raise ValueError("invalid_input")
            rules = {d: r for d, r in old.get("rules", {}).items() if d in keep}
            rules.update(part.get("rules", {}))
            raw = {**old, "datasets": keep + part.get("datasets", []), "rules": rules}
            if owner == "boards":
                raw["all_boards"] = [d for d in old.get("all_boards", []) if d in keep] + part.get("all_boards", [])
            if incoming:
                if (
                    old["source"] != "csv"
                    and not old.get("symbols")
                    and not old.get("markets")
                ):
                    raw["source"] = "auto"
                    for ds in raw["datasets"]:
                        defaults = old if ds in keep else part
                        rule = rules.setdefault(ds, {})
                        rule["source"] = rule.get("source") or defaults["source"]
                        rule["years"] = rule.get("years") or defaults["years"]
                elif old["source"] != incoming.source or old["years"] != incoming.years:
                    raise ValueError("invalid_input")
                raw["targets"] = {**old.get("targets", {}), **part.get("targets", {})}
            incoming = Selection.model_validate(raw)
        if not supported(incoming.model_dump()):
            raise ValueError("unsupported_source")
        schedules.update_task(
            db, owner, collection=incoming, requests_per_minute=data.rate
        )

        if other_active:
            current = db.execute("SELECT schedule_config FROM schedule_task WHERE code=%s", (owner,)).fetchone()["schedule_config"]
            if any(not engine.authorized(current, j["payload"]) for j in other_active):
                raise HTTPException(409, "scope_changed")


def selected(db, code):
    """以当前授权为上界；空数据集不会形成全量请求。"""
    options = members(code)
    ret = {}
    for row in db.execute(
        "SELECT code,schedule_config FROM schedule_task WHERE code=ANY(%s)",
        (list(options),),
    ):
        o = row["code"]
        selection = row["schedule_config"].get("collection") or {}
        ds = [d for d in selection.get("datasets", []) if d in options[o]]
        if ds:
            ret[o] = ds
    return ret


def dispatch(
    db, code, key, now, *, manual=False, special=None, initialize=False, operation=None
):
    """同一触发只冻结勾选的项目。手动执行遇忙整批回滚，定时等待空闲后再派发。"""
    parts = selected(db, code)
    if initialize:
        parts = {k: v for k, v in parts.items() if k == "universe"}
    elif special:
        parts = {
            k: keep
            for k, v in parts.items()
            if (keep := [d for d in v if d in special])
        }
    elif code == "live" and not manual:
        parts = {
            k: keep
            for k, v in parts.items()
            if (keep := [d for d in v if d != "集合竞价"])
        }
    token = f"plan:{code}:{key}"
    previous = db.execute(
        """SELECT id FROM job WHERE payload->>'plan_code'=%s
        AND regexp_replace(request_key, ':[^:]+$', '')=%s ORDER BY id""", (code, token),
    ).fetchall()
    if previous:
        return [r["id"] for r in previous]
    timing = db.execute(
        "SELECT revisions,refresh_minutes FROM collection_plan WHERE code=%s", (code,)
    ).fetchone()
    revisions = operation.revisions if operation else timing["revisions"]
    # 默认执行保留字典和快照，仅让可回放数据按历史范围求差。
    # 显式 history 的兼容接口会过滤不可回放项目，不能用于默认的范围选择。
    previous_jobs = {}
    if operation:
        parts, previous_jobs = modes.scope(db, code, parts, operation)
    # 共用执行器按稳定顺序加锁，保证不同计划同时触发时不会互相覆盖。
    db.execute(
        "SELECT code FROM schedule_task WHERE code=ANY(%s) ORDER BY code FOR UPDATE",
        (list(parts),),
    ).fetchall()
    for owner, datasets in parts.items():
        if db.execute(
            """SELECT 1 FROM job WHERE schedule_code=%s AND state IN ('queued','running')
            AND (NOT payload ? 'unit_dataset' OR payload->>'unit_dataset'=ANY(%s))""",
            (owner, datasets),
        ).fetchone():
            return None
    ids = []
    directory_job = None
    units = [(owner, [ds], None) for owner, group in parts.items() for ds in group]
    if previous_jobs:
        units = [(r["schedule_code"], r["payload"]["selection"]["datasets"], r)
                 for r in previous_jobs.values()]
    # 依赖任务先入队；同批的独立指标可由不同 Worker 领取。
    def priority(unit):
        owner, group, _ = unit
        for rank, ds in enumerate(("同花顺板块目录", "交易状态", "日线")):
            if ds in group:
                return rank
        return 3 if owner in ("reference", "flows") else 4

    for i, (o, group, old) in enumerate(sorted(units, key=priority)):
        mode = None if initialize else "history"
        if old:
            mode = old["payload"].get("operation")
        elif operation:
            mode = operation.mode
        job = engine.enqueue(
            db,
            o,
            token + ":" + o + "-" + str(i),
            "manual" if manual else "scheduled",
            now=now,
            only=group,
            plan_code=code,
            initialize=(
                old["payload"].get("initialize", False)
                if old
                else initialize or (mode == "force" and o == "universe")
            ),
            operation=mode,
            original_cutoff=old["payload"]["daily_end"] if old else None,
            revisions={d: revisions[d] for d in group if d in revisions},
            refresh_minutes=timing["refresh_minutes"].get(group[0]),
            directory_job=directory_job if o == "boards" else None,
        )
        if old:
            if not job:
                raise HTTPException(409, "scope_changed")
            modes.restore(db, job, old)
        if o == "reference" and "同花顺板块目录" in group:
            directory_job = job
        if job:
            ids.append(job)
    if ids:
        db.execute(
            "UPDATE collection_plan SET last_run_at=%s WHERE code=%s", (now, code)
        )
    return ids


def _legacy_boards(db, now, stamp):
    """仅补旧资金时钟已选择的缺榜项。接管、停用和并发领取均不能越过原计划。"""
    plan = db.execute(
        "SELECT managed FROM collection_plan WHERE code='capital' FOR UPDATE SKIP LOCKED"
    ).fetchone()
    if not plan or plan["managed"]:
        return
    row = db.execute(
        "SELECT schedule_config FROM schedule_task WHERE code='flows' AND enabled FOR UPDATE SKIP LOCKED"
    ).fetchone()
    if not row:
        return
    selection = row["schedule_config"].get("collection") or {}
    key = f"collection:flows:boards:{now.date()}:{stamp}"
    if (
        selection.get("source") == "csv"
        or db.execute(
            """SELECT 1 FROM job WHERE schedule_code='flows'
           AND (request_key=%s OR state IN ('queued','running')) LIMIT 1""",
            (key,),
        ).fetchone()
    ):
        return
    missing = [
        ds
        for ds in ("龙虎榜", "席位")
        if ds in selection.get("datasets", [])
        and not db.execute(
            f'SELECT 1 FROM "{table_name(ds)}" WHERE business_date=%s LIMIT 1',
            (now.date(),),
        ).fetchone()
    ]
    if missing:
        engine.enqueue(db, "flows", key, "scheduled", now=now, only=missing, operation="history")


def schedule(db, now):
    """到期计划按上海时间派发。竞价、榜单补查独立去重，避免重跑同计划其他项目。"""
    rows = db.execute(
        "SELECT * FROM collection_plan WHERE managed ORDER BY code FOR UPDATE SKIP LOCKED"
    ).fetchall()
    minute = now.hour * 60 + now.minute
    trading = now.weekday() < 5
    if trading and (rows or 1050 <= minute < 1080):
        calendar = db.execute(
            "SELECT bool_or(is_open) AS opened FROM trade_calendar WHERE business_date=%s AND market IN ('SH','SZ','BJ')",
            (now.date(),),
        ).fetchone()
        trading = calendar["opened"] is not False
    if trading and 1050 <= minute < 1080:
        _legacy_boards(db, now, "1730" if minute < 1070 else "1750")
    for row in rows:
        if not row["enabled"]:
            continue
        code = row["code"]
        due = row["next_run_at"]
        if due and due <= now:
            run = code != "live" or (
                trading and (570 <= minute <= 690 or 780 <= minute <= 900)
            )
            if code in ("capital", "close") and not trading:
                run = False
            if run and dispatch(db, code, str(int(due.timestamp())), now) is None:
                continue
            next_at = schedules.next_runs(
                row["schedule_type"], row["config"], after=now, count=1
            )[0]
            db.execute(
                "UPDATE collection_plan SET next_run_at=%s WHERE code=%s",
                (next_at, code),
            )
        if not trading:
            continue
        if code == "live" and 565 <= minute < 570:
            stamp, extra = "auction", {"集合竞价"}
        elif code == "capital" and 1050 <= minute < 1080:
            stamp = "1730" if minute < 1070 else "1750"
            extra = {"龙虎榜", "席位", "六类池"}
        else:
            continue
        slot = f"{now.date()}:{stamp}"
        if slot == row["extra_slot"]:
            continue
        if code == "capital":
            extra = {
                d
                for d in extra
                if not db.execute(
                    f'SELECT 1 FROM "{table_name(d)}" WHERE business_date=%s LIMIT 1',
                    (now.date(),),
                ).fetchone()
            }
        if not extra or dispatch(db, code, slot, now, special=extra) is not None:
            db.execute(
                "UPDATE collection_plan SET extra_slot=%s WHERE code=%s", (slot, code)
            )
    return {
        r["code"]: r["enabled"]
        for r in db.execute("SELECT code,enabled FROM collection_plan WHERE managed")
    }


def recent_jobs(db, code=None, days=7):
    """先匹配计划再截取最近 30 次执行。旧任务可跨计划，工作台始终只返回一次。"""
    where = ""
    args = []
    if code is not None:
        # 使用执行时的选择，不能按现在的计划配置推断历史归属。
        clauses = []
        for owner, datasets in members(code).items():
            clauses.append(
                "(schedule_code=%s AND (payload->'selection'->'datasets' ?| %s "
                "OR (coalesce(jsonb_array_length(payload->'selection'->'datasets'),0)=0 AND %s)))"
            )
            args.extend([owner, datasets, DEFAULT[owner] == code])
        where = (
            " WHERE payload->>'plan_code'=%s OR payload->'stock_plans' ? %s OR (payload->>'plan_code' IS NULL "
            "AND NOT payload ? 'quote_members' AND payload->>'stock_symbol' IS NULL AND ("
            + " OR ".join(clauses)
            + "))"
        )
        args[:0] = [code, code]
    if days:
        where = (" WHERE (" + where[7:] + ") AND " if where else " WHERE ") + (
            "(kind<>'collection' OR finished_at IS NULL OR finished_at>=now()-make_interval(days=>%s))"
        )
        args.append(days)
    rows = db.execute(
        """WITH matched AS (
        SELECT id, max(id) OVER (PARTITION BY CASE WHEN payload ? 'selected_batch' THEN (payload->>'selected_batch')||':'||(payload->'stock_plans'->>0) WHEN payload->>'plan_code' IS NOT NULL
            AND request_key LIKE 'plan:%%' THEN regexp_replace(request_key, ':[^:]+$', '')
            ELSE id::text END) AS batch_id FROM job"""
        + where
        + """), recent AS (SELECT *, dense_rank() OVER (ORDER BY batch_id DESC) AS pos FROM matched)
        SELECT id,batch_id,kind,schedule_code,payload->>'stock_symbol' AS stock_symbol,
        payload ? 'quote_members' AS watchlist_refresh,trigger_type,created,finished_at,
        state,generation,progress,dataset_progress,result,error,
        payload->'stock_plans' AS stock_plans,payload->'stock_policies' AS stock_policies,
        payload->>'plan_code' AS plan_code,payload->>'unit_dataset' AS unit_dataset, payload->>'selected_origin' AS selected_origin,payload->'selection'->'datasets' AS datasets
        FROM job JOIN recent USING(id) WHERE pos<=30 ORDER BY id DESC""",
        args,
    ).fetchall()
    for row in rows:
        owner = row["schedule_code"]
        plan = row.pop("plan_code")
        datasets = row.pop("datasets") or []
        row["datasets"] = datasets
        stock = row.pop("stock_plans")
        policies = row.pop("stock_policies") or {}
        if stock:
            row["plan_codes"] = stock
        elif plan:
            row["plan_codes"] = [plan]
        elif (
            owner in DEFAULT
            and not row["watchlist_refresh"]
            and not row["stock_symbol"]
        ):
            row["plan_codes"] = list(
                dict.fromkeys(category(owner, d) for d in datasets)
            ) or [DEFAULT[owner]]
        else:
            row["plan_codes"] = []
        # 自选同步可以同时执行多个计划。按提交时的逐项来源组归属，不能按整单展示。
        if len(row["plan_codes"]) > 1:
            mapping = {}
            for ds in datasets:
                group = policies.get(ds, {}).get("group") or owner or OWNER.get(ds)
                if group in DEFAULT:
                    mapping[ds] = category(group, ds)
            if code:
                mapping = {ds: plan for ds, plan in mapping.items() if plan == code}
                row["plan_codes"] = [code]
                for field in ("dataset_progress", "result"):
                    if row[field]:
                        row[field] = [item for item in row[field] if item.get("dataset") in mapping]
            row["dataset_plans"] = mapping
    return rows


class PoolWindows(BaseModel, extra="forbid"):
    """全局股票池窗口按正整数交易日保存。"""

    pick_days: int = Field(strict=True, ge=1, le=2147483647)


def register(app, authenticated, days=7):
    """计划统一保存、执行与停止。底层执行明细沿用任务中心。"""

    from . import diagnostics, quality_plan

    quality_plan.register(app, authenticated)

    diagnostics.register(app, authenticated)

    @app.get("/api/v1/global-settings/pools")
    def read_windows(db=authenticated):
        """读取全局精选交易日数。"""
        return pools.settings(db)

    @app.put("/api/v1/global-settings/pools")
    def save_windows(data: PoolWindows, db=authenticated):
        """原子更新精选窗口，不触发采集或改写在途任务。"""
        db.execute(
            "UPDATE collection_settings SET pick_days=%s",
            (data.pick_days,),
        )
        audit(db, "pool_windows_updated")
        return data

    @app.get("/api/v1/plans/{code}/logs")
    def logs(code: str, db=authenticated):
        """返回统一计划的执行明细，保留原任务编号用于进度及取消。"""
        if code not in NAMES:
            raise HTTPException(404, "not_found")
        return recent_jobs(db, code, days)

    @app.get("/api/v1/plans")
    def index(db=authenticated):
        """只在计划表或依赖字段缺失时提示核查迁移，避免泄露 SQL。"""
        try:
            return list_clocks(db)
        except (UndefinedTable, UndefinedColumn) as exc:
            raise HTTPException(503, "plan_schema_unavailable") from exc

    def list_clocks(db):
        """校验六项基础记录后再组装当前任务，读取不写入默认配置。"""
        rows = {r["code"]: r for r in db.execute("SELECT code,managed,enabled,schedule_type,config,next_run_at,last_run_at,extra_slot,revision,revisions,refresh_minutes FROM collection_plan")}
        if NAMES.keys() - rows.keys():
            raise HTTPException(503, "plan_records_missing")
        active = db.execute("""SELECT id,schedule_code,state,progress,created,finished_at,
            payload->>'plan_code' AS plan_code,payload->'selection'->'datasets' AS datasets
            FROM job WHERE schedule_code IS NOT NULL AND state IN ('queued','running') ORDER BY id""").fetchall()
        for code, title in NAMES.items():
            row = rows[code]
            row.update(
                name=title,
                owners=members(code),
                summary=schedules.describe_schedule(
                    row["schedule_type"], row["config"]
                ),
            )
            row["active"] = [
                j
                for j in active
                if j["plan_code"] == code
                or (
                    not j["plan_code"]
                    and j["schedule_code"] in row["owners"]
                    and any(
                        d in row["owners"][j["schedule_code"]]
                        for d in j["datasets"] or []
                    )
                )
            ]
            # 同一事务派发的子任务共享触发键前缀。不能用最后完成的一项掩盖其他失败。
            row["last"] = db.execute(
                """WITH latest AS (
                SELECT regexp_replace(request_key, ':[^:]+$', '') AS batch FROM job
                WHERE payload->>'plan_code'=%s ORDER BY id DESC LIMIT 1)
                SELECT max(id) AS id, min(created) AS created,max(finished_at) AS finished_at,
                  CASE WHEN count(distinct state)=1 THEN min(state)
                       ELSE 'partial' END AS state FROM job,latest
                WHERE payload->>'plan_code'=%s AND regexp_replace(request_key, ':[^:]+$', '')=latest.batch
                GROUP BY latest.batch""",
                (code, code),
            ).fetchone()
        return [rows[k] for k in NAMES]

    @app.put("/api/v1/plans/{code}")
    def save(code: str, data: Change, db=authenticated):
        if code not in NAMES:
            raise HTTPException(404, "not_found")
        row = db.execute(
            "SELECT * FROM collection_plan WHERE code=%s FOR UPDATE", (code,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "not_found")
        if row["revision"] != data.revision:
            raise HTTPException(409, "scope_changed")
        try:
            timing = schedules.validate_schedule(data.schedule_type, data.config)
            if data.parts is not None:
                apply_parts(db, code, data)
            allowed = {ds for group in selected(db, code).values() for ds in group}
            if data.revisions is not None and set(data.revisions) - allowed:
                raise ValueError("invalid_input")
            revisions = row["revisions"] if data.revisions is None else data.revisions
            revisions = {d: n for d, n in revisions.items() if d in allowed}
            intervals = row["refresh_minutes"] if data.refresh_minutes is None else data.refresh_minutes
            if data.refresh_minutes is not None and any(
                ds not in allowed or POLICY[ds] != "whole" or not 1 <= minutes < 1440
                for ds, minutes in intervals.items()
            ):
                raise ValueError("invalid_input")
            intervals = {ds: minutes for ds, minutes in intervals.items() if ds in allowed}
            if data.enabled and not allowed:
                raise ValueError("invalid_input")
            at = (
                schedules.next_runs(
                    data.schedule_type, timing, after=datetime.now(ZONE), count=1
                )[0]
                if data.enabled
                else None
            )
        except ValueError as exc:
            raise HTTPException(422, "invalid_input") from exc
        db.execute(
            """UPDATE collection_plan SET managed=true,enabled=%s,config=%s,schedule_type=%s,
            next_run_at=%s,revisions=%s,refresh_minutes=%s,revision=revision+1 WHERE code=%s""",
            (
                data.enabled,
                Jsonb(timing),
                data.schedule_type,
                at,
                Jsonb(revisions),
                Jsonb(intervals),
                code,
            ),
        )
        managed_codes = {
            r["code"]
            for r in db.execute("SELECT code FROM collection_plan WHERE managed")
        }
        # 仍有未接管项目时只保留这些项目的原时钟。
        db.execute(
            """UPDATE schedule_task SET enabled=false,next_run_at=NULL
            WHERE enabled AND code=ANY(%s)""",
            (
                [
                    r["code"]
                    for r in db.execute(
                        "SELECT code,schedule_config FROM schedule_task WHERE enabled"
                    )
                    if r["code"] in members(code)
                    and all(
                        category(r["code"], d) in managed_codes
                        for d in (r["schedule_config"].get("collection") or {}).get(
                            "datasets", []
                        )
                    )
                ],
            ),
        )
        audit(db, "plan_updated:" + code)
        return {"ok": True}

    @app.post("/api/v1/plans/{code}/run")
    def run(
        code: str,
        initialize: bool = False,
        dataset: str | None = None,
        operation: modes.Operation | None = None,
        idempotency_key: str = Header(min_length=1, max_length=100),
        db=authenticated,
    ):
        if code not in NAMES:
            raise HTTPException(404, "not_found")
        if not db.execute(
            "SELECT 1 FROM collection_plan WHERE code=%s FOR UPDATE", (code,)
        ).fetchone():
            raise HTTPException(404, "not_found")
        if dataset is not None and (operation or initialize or not any(
            dataset in group for group in selected(db, code).values()
        )):
            raise HTTPException(422, "invalid_input")
        if operation and initialize:
            raise HTTPException(422, "invalid_input")
        ids = dispatch(
            db,
            code,
            "manual:" + idempotency_key,
            datetime.now(ZONE),
            manual=True,
            initialize=initialize,
            special=[dataset] if dataset else None,
            operation=operation,
        )
        if not ids:
            raise HTTPException(409, "busy_or_empty")
        return {"ids": ids}

    @app.post("/api/v1/plans/{code}/stop")
    def stop(code: str, db=authenticated):
        rows = db.execute(
            """UPDATE job SET state='cancelled',lease_until=NULL,finished_at=now()
            WHERE payload->>'plan_code'=%s AND state IN ('queued','running') RETURNING id""",
            (code,),
        ).fetchall()
        if not rows:
            raise HTTPException(409, "not_active")
        audit(db, "job_cancelled")
        return {"ids": [r["id"] for r in rows]}

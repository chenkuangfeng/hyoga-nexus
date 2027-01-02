"""六个业务计划直接管理数据集授权、时钟和派发。"""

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
from .catalog import BATCH_DATASETS, BATCH_ONLY, PLAN_DATASETS, PRIMARY_PLAN, Selection, available_markets, supported
from .cursors import DEFAULT_REVISIONS, LOW_FREQUENCY, POLICY
from .tables import table_name

NAMES = {
    "base": "基础数据",
    "live": "实时行情",
    "close": "收盘行情",
    "capital": "资金流向与市场情绪",
    "finance": "财务与公司事件",
    "other": "宏观与其他市场",
}


class Change(BaseModel, extra="forbid"):
    """datasets 按名称提交本计划选择。省略时仅修改时钟，不改数据授权。"""

    revision: int
    enabled: bool
    schedule_type: Literal["daily", "interval", "cron"]
    config: dict
    datasets: dict[str, Selection] | None = None
    revisions: dict[str, modes.RevisionDays] | None = None
    refresh_minutes: dict[str, int] | None = Field(default=None, strict=True)
    rate: int | None = Field(default=None, ge=6, le=200)


def save_datasets(db, code: str, datasets: dict[str, Selection], rate=None):
    """替换单个计划的授权，锁定配置后拒绝在途变更，清空不会回退为全市场。"""
    allowed = PLAN_DATASETS[code]
    if set(datasets).difference(allowed):
        raise ValueError("invalid_input")
    old = {r["dataset"]: r["settings"] for r in db.execute(
        "SELECT dataset,settings FROM collection_dataset WHERE plan_code=%s ORDER BY dataset FOR UPDATE",
        (code,),
    )}
    if db.execute("""SELECT 1 FROM job WHERE payload->>'plan_code'=%s
                     AND state IN ('queued','running')""", (code,)).fetchone():
        raise HTTPException(409, "busy_or_empty")
    batch = {ds for ds, item in datasets.items() if item.exchanges}
    if batch.difference(BATCH_DATASETS.get(code, ())):
        raise ValueError("invalid_input")
    if code == "close" and ((batch and "日线" not in batch) or (set(datasets) & BATCH_ONLY) - batch):
        raise ValueError("invalid_input")
    for ds, item in datasets.items():
        if item.datasets != [ds] or not supported(item.model_dump()):
            raise ValueError("invalid_input")
        if item.exchanges and (
            item.symbols or item.markets or item.targets or item.source == "csv"
            or len(item.exchanges) != len(set(item.exchanges))
            or (ds == "行情快照" and item.source not in ("auto", "tencent"))
            or not set(item.exchanges).intersection(available_markets(item.source, ds))
            or (ds == "日线" and not set(item.exchanges) <= set(available_markets(item.source, ds)))
        ):
            raise ValueError("invalid_input")
    db.execute("DELETE FROM collection_dataset WHERE plan_code=%s", (code,))
    for ds, item in datasets.items():
        selection = item.model_dump(exclude={
            "rules", "retries", "retry_delay", "targets", "exchanges", "all_boards"
        } - item.model_fields_set)
        config = {"collection": selection,
                  "requests_per_minute": rate or old.get(ds, {}).get("requests_per_minute", 60)}
        db.execute("INSERT INTO collection_dataset(plan_code,dataset,settings) VALUES(%s,%s,%s)",
                   (code, ds, Jsonb(config)))


def selected(db, code, *, batch_only=False):
    """只返回本计划已保存的数据集，批量初始化仅处理全市场日线及附加项。"""
    keys = {
        r["dataset"]: r["code"] for r in db.execute(
            "SELECT code,dataset,settings FROM collection_dataset WHERE plan_code=%s ORDER BY dataset",
            (code,),
        ) if not batch_only or (code == "close" and r["settings"]["collection"].get("exchanges"))
    }
    return {keys[ds]: ds for ds in PLAN_DATASETS[code] if ds in keys}


def dispatch(
    db, code, key, now, *, manual=False, special=None, initialize=False, operation=None
):
    """同一触发只冻结勾选的项目。手动执行遇忙整批回滚，定时等待空闲后再派发。"""
    parts = selected(db, code, batch_only=initialize)
    if special is not None:
        parts = {key: ds for key, ds in parts.items() if ds in special}
    elif code == "live" and not manual:
        parts = {key: ds for key, ds in parts.items() if ds != "集合竞价"}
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
    revisions = {**DEFAULT_REVISIONS, **timing["revisions"]}
    if operation:
        revisions = {ds: n for ds, n in revisions.items() if ds in DEFAULT_REVISIONS}
        revisions.update(operation.revisions)
    # 默认执行保留字典和快照，仅让可回放数据按历史范围求差。
    # 显式 history 的兼容接口会过滤不可回放项目，不能用于默认的范围选择。
    previous_jobs = {}
    if operation:
        parts, previous_jobs = modes.scope(db, code, parts, operation)
    # 锁定本次授权，避免与诊断重试、动态股票池跟进并发重复派发。
    db.execute("SELECT code FROM collection_dataset WHERE code=ANY(%s) ORDER BY code FOR UPDATE",
               (list(parts),)).fetchall()
    if db.execute("""SELECT 1 FROM job WHERE dataset_key=ANY(%s)
                     AND state IN ('queued','running')""", (list(parts),)).fetchone():
        return None
    ids = []
    directory_job = None
    status_job = None
    # 依赖先入队，领取阶段仍需检查同批未完成的前置任务。
    priority = {"同花顺板块目录": 0, "交易状态": 1, "日线": 2, "技术指标": 4, "筹码分布": 4}
    for key, ds in sorted(parts.items(), key=lambda pair: priority.get(pair[1], 3)):
        old = previous_jobs.get(key)
        mode = None if initialize else "history"
        if old:
            mode = old["payload"].get("operation")
        elif operation:
            mode = operation.mode
        job = engine.enqueue(
            db,
            key,
            token + ":" + key,
            "manual" if manual else "scheduled",
            now=now,
            plan_code=code,
            initialize=(
                old["payload"].get("initialize", False)
                if old
                else initialize
            ),
            operation=mode,
            original_cutoff=old["payload"]["daily_end"] if old else None,
            revisions={ds: revisions[ds]} if revisions.get(ds) and mode != "force" else {},
            refresh_minutes=timing["refresh_minutes"].get(ds, LOW_FREQUENCY.get(ds, 0) * 1440),
            directory_job=directory_job if ds.startswith("同花顺") else None,
        )
        if old:
            if not job:
                raise HTTPException(409, "scope_changed")
            modes.restore(db, job, old)
        if ds == "交易状态":
            status_job = job
        if ds == "日线" and job and status_job:
            # 仅同一批次的日线可以复用状态任务核实的开休市日。
            db.execute("UPDATE job SET payload=payload || %s WHERE id=%s",
                       (Jsonb({"status_job": status_job}), job))
        if ds == "同花顺板块目录":
            directory_job = job
        if job:
            ids.append(job)
    if ids:
        db.execute(
            "UPDATE collection_plan SET last_run_at=%s WHERE code=%s", (now, code)
        )
    return ids


def schedule(db, now):
    """到期计划按上海时间派发。竞价、榜单补查独立去重，避免重跑同计划其他项目。"""
    rows = db.execute(
        "SELECT * FROM collection_plan WHERE managed AND code=ANY(%s) ORDER BY code FOR UPDATE SKIP LOCKED", (list(NAMES),)
    ).fetchall()
    minute = now.hour * 60 + now.minute
    trading = now.weekday() < 5
    if trading and (rows or 1050 <= minute < 1080):
        calendar = db.execute(
            "SELECT bool_or(is_open) AS opened FROM trade_calendar WHERE business_date=%s AND market IN ('SH','SZ','BJ')",
            (now.date(),),
        ).fetchone()
        trading = calendar["opened"] is not False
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
    return {r["code"]: r["enabled"] for r in rows}


def recent_jobs(db, code=None, days=7):
    """先匹配计划再截取最近 30 次执行。旧任务可跨计划，工作台始终只返回一次。"""
    where = ""
    args = []
    if code is not None:
        where = " WHERE payload->>'plan_code'=%s OR payload->'stock_plans' ? %s"
        args = [code, code]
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
        SELECT id,batch_id,kind,dataset_key,payload->>'stock_symbol' AS stock_symbol,
        coalesce(jsonb_array_length(payload #> '{selection,exchanges}'),0)>0 AS wide,
        payload ? 'quote_members' AS watchlist_refresh,trigger_type,created,finished_at,
        state,generation,progress,dataset_progress,result,error,
        payload->'stock_plans' AS stock_plans,payload->'stock_policies' AS stock_policies,
        payload->>'plan_code' AS plan_code,payload->>'unit_dataset' AS unit_dataset, payload->>'selected_origin' AS selected_origin,payload->'selection'->'datasets' AS datasets
        FROM job JOIN recent USING(id) WHERE pos<=30 ORDER BY id DESC""",
        args,
    ).fetchall()
    for row in rows:
        plan = row.pop("plan_code")
        datasets = row.pop("datasets") or []
        row["datasets"] = datasets
        stock = row.pop("stock_plans")
        policies = row.pop("stock_policies") or {}
        if stock:
            row["plan_codes"] = stock
        elif plan:
            row["plan_codes"] = [plan]
        else:
            row["plan_codes"] = []
        # 自选同步可以同时执行多个计划，只显示当前计划的数据集。
        if len(row["plan_codes"]) > 1:
            mapping = {}
            for ds in datasets:
                if ds in PRIMARY_PLAN:
                    mapping[ds] = policies.get(ds, {}).get("plan") or PRIMARY_PLAN[ds]
            if code:
                mapping = {ds: plan for ds, plan in mapping.items() if plan == code}
                row["plan_codes"] = [code]
                row["datasets"] = list(mapping)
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
        active = db.execute("""SELECT id,kind,error,dataset_key,state,progress,created,finished_at,
            payload->>'plan_code' AS plan_code,payload->'selection'->'datasets' AS datasets
            FROM job WHERE dataset_key IS NOT NULL AND state IN ('queued','running') ORDER BY id""").fetchall()
        for code, title in NAMES.items():
            row = rows[code]
            row.update(
                name=title,
                datasets=PLAN_DATASETS[code],
                default_days={d: LOW_FREQUENCY[d] for d in PLAN_DATASETS[code] if d in LOW_FREQUENCY},
                default_revisions={d: DEFAULT_REVISIONS[d] for d in PLAN_DATASETS[code] if d in DEFAULT_REVISIONS},
                batch=BATCH_DATASETS.get(code, []),
                batch_only=sorted(BATCH_ONLY) if code == "close" else [],
                configured={r["dataset"]: r["settings"] for r in db.execute(
                    "SELECT dataset,settings FROM collection_dataset WHERE plan_code=%s", (code,)
                )},
                summary=schedules.describe_schedule(
                    row["schedule_type"], row["config"]
                ),
            )
            row["active"] = [
                j
                for j in active
                if j["plan_code"] == code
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
            if data.datasets is not None:
                save_datasets(db, code, data.datasets, data.rate)
            allowed = set(selected(db, code).values())
            if data.revisions is not None and set(data.revisions) - allowed:
                raise ValueError("invalid_input")
            revisions = row["revisions"] if data.revisions is None else data.revisions
            revisions = {d: n for d, n in revisions.items() if d in allowed}
            intervals = row["refresh_minutes"] if data.refresh_minutes is None else data.refresh_minutes
            if data.refresh_minutes is not None and any(
                ds not in allowed or not (
                    (POLICY[ds] == "whole" and 1 <= minutes < 1440)
                    or (ds in LOW_FREQUENCY and 1440 <= minutes <= 366 * 1440 and minutes % 1440 == 0)
                )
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
        if dataset is not None and (operation or initialize or dataset not in selected(db, code).values()):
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

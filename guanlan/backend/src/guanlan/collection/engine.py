"""按任务冻结选择，基于 sync_cursor 增量拉取并无版本 UPSERT 写入独立业务表。"""

import hashlib
import json
import re
import subprocess
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import partial

import duckdb
import httpx
from psycopg import Connection
from psycopg.types.json import Jsonb

from .. import stock_tracking, sync
from ..market.pacing import SourceError, cooldown, reserve
from ..market.repository import record_request
from ..market.routing import retry_seconds
from ..market.windows import ZONE, cutoff, start_date
from ..research import sources
from ..service import audit
from ..warehouse import TABLES as PARQUET_TABLES
from . import (
    calendars,
    closing,
    coverage,
    daily_history,
    events,
    feeds,
    indicators,
    licensed,
    modes,
    pools,
    preflight,
    query,
    receipts,
    recovery,
    reliability,
    status_history,
    stock_dates,
    tushare,
    universe,
)
from .catalog import (
    DERIVED,
    EASTMONEY_ROUTES,
    OWNER,
    OWNERS,
    SCHEMA,
    STATEMENTS,
    available_markets,
    candidates,
    is_market_wide,
    resolve_targets,
    supported,
)
from .progress import DatasetProgress
from .public_catalog import DATASETS, DEFAULTS
from .tables import (
    identity_components,
    incremental_ranges,
    strategy_of,
    table_columns,
    table_name,
)
from .tet import Fetcher


class Stopped(Exception):
    """执行租约或范围不再有效。"""


def enqueue(
    db,
    code,
    key,
    trigger,
    *,
    repair: tuple[str, date] | None = None,
    repairs: list[tuple[str, date]] | None = None,
    snapshot: tuple[str, date] | None = None,
    initialize=False,
    retry_from=None,
    fill=None,
    now=None,
    follow=None,
    only=None,
    plan_code=None,
    directory_job=None,
    operation=None,
    revisions=None,
    original_cutoff=None,
):
    """空选择、无匹配自选股或已有在途任务时不创建第二份工作。"""
    row = db.execute(
        "SELECT schedule_config FROM schedule_task WHERE code=%s FOR UPDATE", (code,)
    ).fetchone()
    config = row["schedule_config"]
    selection = config.get("collection")
    authorization=selection
    if selection and only is not None:
        subset=[ds for ds in selection["datasets"] if ds in only]
        if not subset:
            return None
        selection={**selection,"datasets":subset}
    if not selection or not supported(selection):
        return None
    if fill is not None:
        if (fill not in selection["datasets"] or initialize or trigger != "manual"
                or retry_from is not None or repair or repairs or snapshot):
            raise ValueError("invalid_input")
        operation = "history"
    retry = None
    if retry_from is not None:
        if initialize or trigger != "manual" or repair or repairs or snapshot:
            return None
        existing = db.execute("SELECT id FROM job WHERE schedule_code=%s AND request_key=%s", (code, key)).fetchone()
        if existing:
            return existing["id"]
        retry = recovery.retry_scope(db, code, retry_from, authorization)
        if not retry:
            raise ValueError("retry_unavailable")
        if only is not None:
            retry["scope"] = {ds: targets for ds, targets in retry["scope"].items() if ds in only}
            if not retry["scope"]:
                raise ValueError("retry_unavailable")
        initialize = retry["initialize"]
        operation, revisions = retry["operation"], retry["revisions"]
    now = now or datetime.now(ZONE)
    if initialize and (code != "universe" or trigger != "manual"):
        return None
    # 收盘后允许已授权计划在研究发布前取得当天行情。
    close_day = now.date() if now.hour >= 16 else cutoff(now)
    if original_cutoff:
        close_day = date.fromisoformat(original_cutoff)
    if retry and (operation or revisions):
        close_day = date.fromisoformat(retry["daily_end"])
    watch_symbols = []
    if repairs:
        if selection["source"] == "csv" or "日线" not in selection["datasets"]:
            return None
        previous = db.execute(
            "SELECT id FROM job WHERE schedule_code=%s AND request_key=%s", (code, key)
        ).fetchone()
        if previous:
            return previous["id"]
        watch_symbols = sorted({stock for stock, _ in repairs})
        frozen = []
        scope = query.browse_scope(db, "日线", "", None, None, 1, code == "universe")
        if not scope:
            return None
        for stock in watch_symbols:
            if stock not in scope["symbols"] or stock[:2] not in scope["markets"]:
                return None
            member = None
            if code != "universe":
                member = db.execute(
                    "SELECT added_at FROM watchlist_item WHERE symbol=%s FOR SHARE", (stock,)
                ).fetchone()
                if not member:
                    return None
            days = [day for sym, day in repairs if sym == stock]
            gaps = coverage.daily_gaps(db, {**scope, "filter": stock})
            if not gaps or not set(days).issubset(gaps["missing"]):
                return None
            for day in days:
                frozen.append({"symbol": stock, "day": str(day),
                               "added_at": member["added_at"].isoformat() if member else None})
    elif code == "quotes":
        watch_symbols = universe.quote_targets(db, selection["exchanges"], now, trigger == "scheduled")
    elif code == "universe":
        watch_symbols = universe.targets(
            db, selection, close_day, initialize or operation == "history", scheduled=trigger == "scheduled"
        )
        if not watch_symbols:
            return None
    elif (
        selection["source"] != "csv"
        and not selection.get("symbols")
        and any(
            not is_market_wide(selection["source"], ds) for ds in selection["datasets"]
        )
    ):
        watch_symbols = [
            r["symbol"]
            for r in db.execute("SELECT symbol FROM watchlist_item ORDER BY symbol FOR SHARE").fetchall()
        ]
    fill = fill or (retry or {}).get("fill")
    shared = {}
    targets, _ = pools.resolve(
        db, selection, watch_symbols, now.date(), shared=shared
    )
    if follow:
        targets = [
            (ds, m, matched)
            for ds, m, group in targets
            if (matched := sorted(set(group).intersection(follow.get(ds, []))))
        ]
    targets = recovery.restrict(targets, retry)
    if not targets or (fill and not any(ds == fill for ds, _, _ in targets)):
        return None
    payload = {
        "daily_end": str(close_day),
        "selection": selection,
        "watchlist_symbols": watch_symbols,
        "rate": config["requests_per_minute"],
        "end": str(now.date()),
    }
    if only is not None:
        payload["authorization"]=authorization
    if retry and (operation or revisions):
        payload["end"] = retry["end"]
    if operation or revisions:
        payload.update(operation=operation, revisions=revisions or {}, force=operation == "force")
    if plan_code:
        payload["plan_code"]=plan_code
        if len(selection["datasets"]) == 1:
            payload["unit_dataset"] = selection["datasets"][0]
    if selection.get("rules"):
        payload["resolved"] = [t for t in targets if not fill or t[0] == fill]
    if code == "quotes":
        payload["market_symbols"] = payload.pop("watchlist_symbols")
    if code == "universe":
        payload["market_symbols"] = payload.pop("watchlist_symbols")
        payload["initialize"] = initialize
        payload["unified_window"] = True
        if "日线" in selection["datasets"] and len(watch_symbols) >= daily_history.MINIMUM:
            # 冻结优先级，防止实收变化导致恢复时错过未执行的证券。
            present = stock_tracking.bounds(db, "日线", watch_symbols)
            payload["daily_first"] = [s for s in watch_symbols if s not in present]
        payload["end"] = payload["daily_end"]
        if "交易状态" in selection["datasets"] and not initialize and trigger == "manual":
            previous = db.execute(
                """SELECT state,payload->>'end' AS cutoff FROM job
                   WHERE schedule_code='universe' AND payload->'selection'->'datasets' ? '交易状态'
                   ORDER BY id DESC LIMIT 1"""
            ).fetchone()
            if previous and previous["state"] == "cancelled" and previous["cutoff"] == payload["end"]:
                payload["resume_status"] = True

    if repairs:
        payload["repairs"] = frozen
    if fill:
        payload["fill"] = fill
    if (fill or retry) and payload.get("watchlist_symbols"):
        selected = sorted({s for ds, _, group in targets if not fill or ds == fill for s in group})
        payload["recovery_members"] = {
            r["symbol"]: r["added_at"].isoformat()
            for r in db.execute("SELECT symbol,added_at FROM watchlist_item WHERE symbol=ANY(%s)", (selected,))
        }
    full = universe.full_boards(selection)
    members = [ds for ds, _, _ in targets if ds in full]
    if members and directory_job:
        # 首次同步时本地目录可能为空，由领取事务在前置任务完成后冻结名称。
        payload["directory_job"] = directory_job
    elif members:
        # 目录缺失只影响依赖该类别的项目，不能连带跳过同一计划的指数或指定名单。
        payload["member_targets"] = {
            ds: universe.directory(db, {"datasets": [ds]}, now.date()).get(ds, []) for ds in members
        }
        if not plan_code and not any(payload["member_targets"].values()) and len(targets) == len(members):
            return None
    if retry:
        payload["retry"] = retry
        for ds, names in payload.get("member_targets", {}).items():
            if ds in retry["scope"]:
                failed = set(retry["scope"][ds].get("SH", []))
                payload["member_targets"][ds] = [n for n in names if n in failed]
                if not payload["member_targets"][ds]:
                    raise ValueError("retry_unavailable")
    if snapshot:
        dataset, requested = snapshot
        if (OWNER.get(dataset) != code or dataset not in ("历史成分", "六类池")
                or dataset not in selection["datasets"] or selection["source"] == "csv"
                or not start_date(now.date(), selection["years"]) <= requested <= now.date()):
            return None
        payload["snapshot"] = {"dataset": dataset, "day": str(requested)}
    if repair:
        symbol, day = repair
        if "日线" not in selection["datasets"] or selection["source"] == "csv":
            return None
        scope = query.browse_scope(db, "日线", symbol, day, day, 1)
        if not scope or symbol != scope["filter"] or symbol not in scope["symbols"]:
            return None
        previous = db.execute(
            "SELECT id FROM job WHERE schedule_code=%s AND request_key=%s", (code, key)
        ).fetchone()
        if previous:
            return previous["id"]
        gaps = coverage.daily_gaps(db, scope)
        if not gaps or day not in gaps["missing"]:
            return None
        payload["repair"] = {"symbol": symbol, "day": str(day)}
        if not selection.get("symbols"):
            member = db.execute(
                "SELECT added_at FROM watchlist_item WHERE symbol=%s FOR SHARE", (symbol,)
            ).fetchone()
            if not member:
                return None
            payload["repair"]["added_at"] = member["added_at"].isoformat()
    # schedule_task 已加行锁，旧整组任务与新数据集任务不能交叠。
    if db.execute(
        """SELECT 1 FROM job WHERE schedule_code=%s AND state IN ('queued','running')
           AND request_key<>%s AND (%s::text IS NULL OR NOT payload ? 'unit_dataset'
           OR payload->>'unit_dataset'=%s)""",
        (code, key, payload.get("unit_dataset"), payload.get("unit_dataset")),
    ).fetchone():
        return None
    initial, percent = modes.interrupted(db, code, payload)
    job = db.execute(
        """INSERT INTO job(kind,schedule_code,request_key,payload,trigger_type,dataset_progress,progress)
        VALUES('collection',%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
        (code, key, Jsonb(payload), trigger, Jsonb(initial) if initial else None, percent),
    ).fetchone()
    if job and code in ("universe", "quotes"):
        universe.register_shared(db, selection, watch_symbols)
    if job and payload.get("resolved"):
        for ds, _, group in targets:
            group = sorted(shared.get(ds, set()).intersection(group))
            if group and (not fill or ds == fill):
                db.execute(
                    "INSERT INTO shared_security SELECT unnest(%s::text[]) ON CONFLICT DO NOTHING",
                    (group,),
                )
                db.execute(
                    "INSERT INTO shared_dataset SELECT unnest(%s::text[]),%s ON CONFLICT DO NOTHING",
                    (group, ds),
                )
    if not job:
        job = db.execute(
            "SELECT id FROM job WHERE schedule_code=%s AND request_key=%s", (code, key)
        ).fetchone()
    if job:
        audit(db, "collection_submitted:" + code)
        return job["id"]
    return None


class StockSyncConflict(Exception):
    """同一自选股已有不同范围的在途任务。"""


def _stock_groups(db, symbol: str, groups: set[str] | None) -> dict[str, dict]:
    """逐组核对已保存的个股项目。定时开关不改变手动范围，公共和 CSV 项不外推。"""
    result = {}
    market = symbol.split(".")[0]
    for row in db.execute(
        """SELECT code,schedule_config->'collection' AS plan,
                  schedule_config->'requests_per_minute' AS rate FROM schedule_task
           WHERE kind='collection' AND code NOT IN ('universe','quotes')
           AND (%s::text[] IS NULL OR code=ANY(%s)) ORDER BY code FOR SHARE""",
        (sorted(groups) if groups is not None else None,) * 2,
    ):
        plan = row["plan"]
        if not plan or plan["source"] == "csv":
            continue
        if plan.get("markets") and market not in plan["markets"]:
            continue
        if plan.get("symbols") and symbol not in plan["symbols"]:
            continue
        selected = {
            ds
            for ds in plan["datasets"]
            if row["code"] in OWNERS.get(ds, ())
            and not is_market_wide("auto", ds)
            and market
            in available_markets(
                plan.get("rules", {}).get(ds, {}).get("source") or plan["source"], ds
            )
            and market in available_markets("auto", ds)
        }
        if selected:
            policy = {
                "group": row["code"], "source": plan["source"], "years": plan["years"],
                "rate": row["rate"] or 60, "retries": plan.get("retries", 1),
                "retry_delay": plan.get("retry_delay", 2),
            }
            if plan.get("rules"):
                selected &= {
                    ds
                    for ds, _, group in pools.resolve(
                        db, plan, [symbol], datetime.now(ZONE).date()
                    )[0]
                    if symbol in group
                }
            if selected:
                result[row["code"]] = {
                    ds: {
                        **policy,
                        **{
                            k: v
                            for k, v in plan.get("rules", {}).get(ds, {}).items()
                            if k in ("source", "years") and v
                        },
                    }
                    for ds in selected
                }
    return result


def stock_plans(db, symbol: str, configured: dict | None = None) -> dict:
    """把已授权单股项目映射到统一计划，预览和提交使用同一份逐项规则。"""
    from .plans import NAMES, category

    if configured is None:
        configured = _stock_groups(db, symbol, None)
    plans = {code: {"code": code, "name": name, "items": []} for code, name in NAMES.items()}
    policies = _stock_policies(configured)
    for ds in OWNER:
        if ds in policies:
            policy = policies[ds]
            code = category(policy["group"], ds)
            plans[code]["items"].append({
                "dataset": ds, "source": policy["source"], "years": policy["years"],
                "rate": policy["rate"], "retries": policy["retries"],
            })
    return plans


def _stock_policies(groups: dict[str, dict]) -> dict[str, dict]:
    """跨组仅执行一次。优先目录所属组，再按稳定的组代码顺序选取。"""
    policies = {}
    for code in sorted(groups):
        for ds, policy in groups[code].items():
            if ds not in policies or OWNER[ds] == code:
                policies[ds] = policy
    return policies


def _quote_options(db) -> dict:
    """自选即时快照独立授权，使用实时计划的请求节奏和重试设置。"""
    config = db.execute(
        "SELECT schedule_config FROM schedule_task WHERE code='realtime' FOR SHARE"
    ).fetchone()["schedule_config"]
    plan = config.get("collection") or {}
    return {
        "rate": config.get("requests_per_minute", 60), "retries": plan.get("retries", 1),
        "retry_delay": plan.get("retry_delay", 2),
    }


def enqueue_quotes(db, symbols: list[str] | None, key: str) -> dict:
    """冻结自选加入时间，复用同范围在途请求，领取时与其他行情任务互斥。"""
    options = _quote_options(db)
    rows = db.execute(
        """SELECT symbol,added_at FROM watchlist_item
           WHERE %s OR symbol=ANY(%s::text[]) ORDER BY symbol FOR UPDATE""",
        (symbols is None, symbols or []),
    ).fetchall()
    if not rows:
        return {"job_id": None, "reused": False}
    members = {r["symbol"]: r["added_at"].isoformat() for r in rows}
    now = datetime.now(ZONE)
    payload = {
        "symbols": list(members), "dataset": "行情快照", "quote_members": members,
        "end": str(now.date()), "rate": options["rate"],
        "selection": {
            "source": "tencent", "datasets": ["行情快照"], "symbols": list(members),
            "years": 1, "retries": options["retries"], "retry_delay": options["retry_delay"],
        },
    }
    active = db.execute(
        """SELECT id FROM job WHERE kind='collection' AND schedule_code IS NULL
           AND state IN ('queued','running') AND payload=%s""", (Jsonb(payload),)
    ).fetchone()
    if active:
        return {"job_id": active["id"], "reused": True}
    job = db.execute(
        """INSERT INTO job(kind,request_key,payload,trigger_type)
           VALUES('collection',%s,%s,'manual') RETURNING id""", (key, Jsonb(payload))
    ).fetchone()
    audit(db, "collection_submitted:watchlist_quotes")
    return {"job_id": job["id"], "reused": False}


def enqueue_stock(
    db: Connection,
    symbol: str,
    key: str,
    groups: set[str] | None = None,
    *,
    dataset: str | None = None,
    plan_codes: set[str] | None = None,
    force: bool = False,
) -> dict | None:
    """按自选成员、数据集和刷新模式复用任务，范围或模式不一致时抛 StockSyncConflict。"""
    row = db.execute(
        "SELECT market,added_at FROM watchlist_item WHERE symbol=%s FOR UPDATE", (symbol,)
    ).fetchone()
    if not row:
        return None
    added = row["added_at"].isoformat()
    policies = {}
    if dataset is not None:
        # 监控修复的授权由质量检查范围单独核验，仅允许指定项。
        if (groups is not None or dataset not in OWNER or is_market_wide("auto", dataset)
                or row["market"] not in available_markets("auto", dataset)):
            raise ValueError("invalid_input")
        datasets = [dataset]
        force = True
    else:
        configured = _stock_groups(db, symbol, groups)
        if plan_codes is not None:
            options = stock_plans(db, symbol, configured)
            if groups is not None or not plan_codes or any(
                code not in options or not options[code]["items"] for code in plan_codes
            ):
                raise ValueError("invalid_stock_groups")
            # 一个执行器可能服务不同时间的计划，只冻结本次勾选的数据集。
            selected = {
                item["dataset"] for code in plan_codes for item in options[code]["items"]
            }
            configured = {
                owner: {ds: policy for ds, policy in items.items() if ds in selected}
                for owner, items in configured.items() if selected.intersection(items)
            }
        if not configured or (groups is not None and set(configured) != groups):
            raise ValueError("invalid_stock_groups")
        # 在各组内过滤之后再取并集，按目录顺序冻结，避免分钟等共享项目重复派发。
        policies = _stock_policies(configured)
        datasets = [ds for ds in OWNER if ds in policies]
    active = db.execute(
        """SELECT id, payload->'selection'->'datasets' AS datasets, payload->'stock_policies' AS policies,
           COALESCE((payload->>'force')::boolean,false) AS force
           FROM job WHERE kind='collection' AND schedule_code IS NULL
           AND state IN ('queued','running') AND payload->>'stock_symbol'=%s
           AND payload->>'added_at'=%s""", (symbol, added)
    ).fetchone()
    if active:
        if (active["force"] != force or set(active["datasets"]) != set(datasets)
                or (active["policies"] or {}) != policies):
            raise StockSyncConflict
        return {"job_id": active["id"], "reused": True}

    now = datetime.now(ZONE)
    payload = {
        "stock_symbol": symbol, "added_at": added, "force": force,
        "daily_end": str(cutoff(now)), "end": str(now.date()), "rate": 60,
        "selection": {
            "source": "auto", "symbols": [symbol], "markets": [row["market"]],
            "datasets": datasets, "years": 10, "retries": 1, "retry_delay": 2,
        },
    }
    if dataset is None:
        if plan_codes:
            payload["stock_plans"] = sorted(plan_codes)
        payload["stock_groups"] = sorted(configured)
        payload["stock_policies"] = policies
        # 总选择供目标解析和队列互斥。执行时每个数据集都使用自己冻结的参数。
        first = policies[datasets[0]]
        payload["rate"] = first["rate"]
        payload["selection"].update(
            years=max(p["years"] for p in policies.values()),
            source=first["source"] if len({p["source"] for p in policies.values()}) == 1 else "auto",
            retries=first["retries"], retry_delay=first["retry_delay"],
        )
    else:
        payload["quality_repair"] = dataset
    if force and "技术指标" in datasets:
        payload["rebuild_technical"] = True
    job = db.execute(
        """INSERT INTO job(kind,request_key,payload,trigger_type)
           VALUES('collection',%s,%s,'manual') RETURNING id""",
        (key, Jsonb(payload)),
    ).fetchone()
    audit(db, "collection_submitted:stock")
    return {"job_id": job["id"], "reused": False}


def authorized(config, payload):
    """共享执行器按冻结数据集核对等效配置，其他计划的选择不影响当前任务。"""
    current = config.get("collection") or {}
    original = payload.get("authorization", payload["selection"])
    ds = payload.get("unit_dataset")
    if not ds or current == original:
        return current == original

    from .catalog import Rule, Selection

    def scope(selection):
        selection = Selection.model_validate(selection).model_dump()
        rule = Rule.model_validate(selection.get("rules", {}).get(ds, {})).model_dump()
        return (
            ds in selection.get("datasets", []),
            rule.get("source") or selection.get("source"),
            rule.get("years") or selection.get("years"),
            {k: v for k, v in rule.items() if k not in ("source", "years")},
            ds in selection.get("all_boards", []),
            {k: v for k, v in selection.items() if k not in
             ("source", "years", "datasets", "rules", "all_boards", "targets")},
            selection.get("targets", {}).get(universe.THS_KINDS.get(ds,ds)),
        )
    return scope(current) == scope(original)


def guard(db, task, progress):
    """持有计划共享锁到本次事务结束，缩小范围或调整来源时终止旧快照。"""
    payload = task["payload"]
    if task.get("vendor") and not sources.allowed(db, task["vendor"], task.get("dataset")):
        raise Stopped
    if payload.get("selected_members"):
        from .selected_stocks import members as current_members

        frozen = payload["selected_members"]
        if (current_members(db, payload["selected_origin"], list(frozen)) != frozen
                or not sync.heartbeat(db, task, progress)):
            raise Stopped
        return
    if members := payload.get("recovery_members"):
        batch = task.get("recovery_batch", list(members))
        if payload.get("resolved"):
            batch = [s for s in batch if s in members]
        current = db.execute(
            "SELECT symbol,added_at FROM watchlist_item WHERE symbol=ANY(%s) ORDER BY symbol FOR SHARE",
            (batch,),
        ).fetchall()
        if len(current) != len(batch) or any(
            members.get(r["symbol"]) != r["added_at"].isoformat() for r in current
        ):
            raise Stopped
    if "quote_members" in payload:
        options = _quote_options(db)
        members = payload["quote_members"]
        batch = task.get("quote_batch", list(members))
        rows = db.execute(
            "SELECT symbol,added_at FROM watchlist_item WHERE symbol=ANY(%s) ORDER BY symbol FOR SHARE",
            (batch,),
        ).fetchall()
        if (len(rows) != len(batch)
                or any(members.get(r["symbol"]) != r["added_at"].isoformat() for r in rows)
                or options["rate"] != payload["rate"]
                or any(options[k] != payload["selection"][k] for k in ("retries", "retry_delay"))
                or not sync.heartbeat(db, task, progress)):
            raise Stopped
        return
    if "stock_symbol" in payload:
        # 只允许继续执行冻结范围。计划新增项目不追加入队任务，撤销后停止出站及写入。
        if not payload.get("quality_repair"):
            codes = payload.get("stock_groups")
            allowed = _stock_groups(db, payload["stock_symbol"], set(codes) if codes else None)
            current = _stock_policies(allowed)
            frozen = payload.get("stock_policies", {})
            if any(ds not in current or (frozen and current[ds] != frozen.get(ds))
                   for ds in payload["selection"]["datasets"]):
                raise Stopped
        # 移出再加入也不能恢复旧授权。
        if not db.execute(
            "SELECT 1 FROM watchlist_item WHERE symbol=%s AND added_at=%s FOR SHARE",
            (payload["stock_symbol"], payload["added_at"]),
        ).fetchone() or not sync.heartbeat(db, task, progress):
            raise Stopped
        return
    row = db.execute(
        "SELECT schedule_config FROM schedule_task WHERE code=%s FOR SHARE",
        (task["schedule_code"],),
    ).fetchone()
    config = row["schedule_config"]
    repair = payload.get("repair")
    if repair and repair.get("added_at") and not db.execute(
        "SELECT 1 FROM watchlist_item WHERE symbol=%s AND added_at=%s FOR SHARE",
        (repair["symbol"], repair["added_at"]),
    ).fetchone():
        raise Stopped
    if (
        not authorized(config, payload)
        # 数据集任务沿用派发时的速率，其他计划保存的新速率从下次派发生效。
        or (not payload.get("unit_dataset") and config.get("requests_per_minute") != payload["rate"])
        or not sync.heartbeat(db, task, progress)
    ):
        raise Stopped


def gate(cfg, task, progress, source):
    """跨分组串行分配供应商请求时隙，等待期间释放连接、复核取消状态。"""
    while True:
        with cfg.db() as db:
            guard(db, task, progress)
            rate = task["payload"]["rate"]
            if "backoff" in task:
                rate = task["backoff"].rate(source, task["dataset"], rate)
            if source == "tushare_pro":
                rate = min(rate, 50)
            acquired = reserve(db, tushare.pace_key(source, task.get("dataset"), task.get("market")), rate)
        if acquired:
            return
        time.sleep(0.5)


def normalize(ds, market, row):
    """按字典检查业务键和数值，保留来源独有字段。行情快照统一使用股和元。"""
    if ds == "行情快照":
        for alias in ("volume", "amount"):
            value = row.pop(alias, None)
            if value is not None:
                row.setdefault("cum_" + alias, value)
        row.pop("raw_volume", None)
    spec = SCHEMA[ds]
    sid = row.get("security_id", "")
    if row.get("exchange", market) != market:
        raise ValueError("identity")
    if any(not str(row.get(key) or "").strip() for key in spec["keys"]):
        raise ValueError("missing_field")
    if sid and not re.fullmatch(
        market + (r"\.[0-9]{5}" if market == "HK" else r"\.[0-9]{6}"), sid
    ):
        raise ValueError("identity")
    for field, (_, unit, rule) in spec["fields"].items():
        value = row.get(field)
        if value in (None, "", "--", "-"):
            if rule in ("必填", "键必填"):
                raise ValueError("missing_field")
            row.pop(field, None)
        elif unit == "日期":
            row[field] = feeds.day(value)
        elif unit == "带时区时间":
            stamp = datetime.fromisoformat(value)
            if not stamp.tzinfo:
                raise ValueError("timezone")
            row[field] = stamp.astimezone(ZONE).isoformat()
        elif unit == "布尔":
            row[field] = {"true": True, "false": False, "1": True, "0": False}[
                str(value).lower()
            ]
        elif unit == "列表":
            if isinstance(value, str):
                row[field] = json.loads(value)
            if not isinstance(row[field], list):
                raise ValueError("invalid_list")
        elif unit != "文本":
            number = Decimal(str(value))
            if not number.is_finite() or (unit == "整数" and number != int(number)):
                raise ValueError("number")
            row[field] = str(number)
    if ds in ("证券", "历史成分"):
        if row.get("valid_to") and row["valid_to"] <= row["valid_from"]:
            raise ValueError("invalid_period")
        if row.get("list_date") and row.get("delist_date") and row["list_date"] > row["delist_date"]:
            raise ValueError("invalid_period")
    if ds == "日线":
        if row["adjust"] != "none":
            raise ValueError("invalid_bar")
        currency = "HKD" if market == "HK" else "CNY"
        if row.get("currency", currency) != currency:
            raise ValueError("identity")
        # 仅核对显式给出的换算关系，缺单位时不推测每手股数。
        multiplier = {"share": 1, "lot_100": 100}.get(row.get("volume_unit"))
        if (
            multiplier
            and "raw_volume" in row
            and "volume" in row
            and Decimal(row["raw_volume"]) * multiplier != Decimal(row["volume"])
        ):
            raise ValueError("invalid_bar")
        # 停牌时可为零，缺失值已按字典移除。涨跌额和涨跌幅允许为负。
        for field in ("raw_volume", "volume", "amount", "turnover", "amplitude"):
            if field in row and Decimal(row[field]) < 0:
                raise ValueError("invalid_bar")
    if ds in ("分钟", "日线") or (ds == "指数" and {"open", "high", "low", "close"} <= row.keys()):
        o, h, l, c = (Decimal(row[k]) for k in ("open", "high", "low", "close"))
        if not 0 < l <= min(o, c) <= max(o, c) <= h:
            raise ValueError("invalid_bar")
    raw = next(
        (
            row[k]
            for k in (
                "as_of",
                "trade_date",
                "calendar_date",
                "report_period",
                "event_date",
                "effective_date",
                "valid_from",
                "as_of_date",
                "snapshot_at",
                "quote_at",
                "end_at",
                "start_at",
                "holding_date",
                "auction_at",
                "vintage_at",
                "fix_at",
                "pledge_date",
                "unlock_date",
                "event_at",
                "ex_date",
                "record_date",
                "end_date",
                "start_date",
            )
            if row.get(k)
        ),
        None,
    )
    if not raw:
        raise ValueError("missing_date")
    if ds in ("证券", "历史成分"):
        raw = row["valid_from"]
    elif ds == "日线":
        raw = row["trade_date"]
    business = feeds.day(str(raw)[:10])
    identity = hashlib.sha256(
        json.dumps(
            identity_components(ds, sid, business, row), ensure_ascii=False
        ).encode()
    ).hexdigest()
    return identity, business, sid, row


def store_daily(db, task, market, source, rows, *, changes=None):
    """非腾讯日线（东财、BaoStock、CSV）按分区合并到 Parquet，主键不含 provider。"""
    currency = "HKD" if market == "HK" else "CNY"
    records = []
    first_days = {}
    for item in rows:
        b = item["b"]
        sym = item["s"]
        d = item["d"]
        if not sym:
            continue
        first_days[sym] = min(first_days.get(sym, d), d)
        records.append(
            {
                "symbol": sym,
                "day": d,
                "currency": b.get("currency") or currency,
                "adjust": b.get("adjust") or "none",
                "opening": b["open"],
                "high": b["high"],
                "low": b["low"],
                "closing": b["close"],
                "previous_close": b.get("previous_close"),
                "reference_price": b.get("reference_price"),
                "raw_volume": b.get("raw_volume"),
                "volume_unit": (
                    b.get("volume_unit")
                    if b.get("raw_volume") is not None or b.get("volume") is not None
                    else None
                ),
                "volume": b.get("volume"),
                "amount": b.get("amount"),
                "turnover": b.get("turnover"),
                "turnover_basis": (
                    b.get("turnover_basis") if b.get("turnover") is not None else None
                ),
                "change": b.get("change"),
                "change_pct": b.get("change_pct"),
                "amplitude": b.get("amplitude"),
            }
        )
    if not records:
        return 0
    receipts.record(db, task["id"], "日线", market, source, rows)
    written = db.merge(
        "daily_bar", [{**r, "provider": source, "job_id": task["id"]} for r in records], changes=changes
    )
    if not task.get("payload", {}).get("repair"):
        if len(first_days) > 1:
            # 只记实收首日，不把请求跨过的未返回日期标为覆盖。
            db.execute("""INSERT INTO sync_cursor(dataset,market,symbol,requested_from,last_synced_at)
                       SELECT '日线',left(s,2),s,d,clock_timestamp()
                       FROM unnest(%s::text[],%s::date[]) AS t(s,d) ORDER BY s
                       ON CONFLICT(dataset,market,symbol) DO UPDATE SET
                       requested_from=least(sync_cursor.requested_from,excluded.requested_from),
                       last_synced_at=excluded.last_synced_at""",(list(first_days),list(first_days.values())))
        else:
            for sym, day in first_days.items():
                record_request(db, sym, day)
    return written


def store(db, task, ds, market, source, rows, *, changes=None):
    """按业务键写入独立强类型表，关键关系由数据库触发器保留版本。"""
    tbl = table_name(ds)
    cols = table_columns(ds)
    col_names = [c for c, _ in cols]
    col_set = set(col_names)

    payload_rows = []
    for item in rows:
        body = item["b"]
        rec = {
            "_k": item["k"],
            "_d": item["d"],
            "_s": item["s"] or "",
            "_extra": {k: v for k, v in body.items() if k not in col_set},
        }
        for col, pg_type in cols:
            val = body.get(col)
            if val is not None and pg_type == "bigint":
                rec[col] = int(Decimal(str(val)))
            else:
                rec[col] = val
        payload_rows.append(rec)

    if not payload_rows:
        return 0

    receipts.record(db, task["id"], ds, market, source, rows)
    if ds != "指数":
        observations = ((r["_s"], r["_d"]) for r in payload_rows)
        if tbl in PARQUET_TABLES:
            db.track_file_rows(ds, source, observations)
        else:
            stock_tracking.record(db, ds, source, observations)
    if tbl in PARQUET_TABLES:
        return db.merge(
            tbl,
            [
                {
                    "symbol": r["_s"],
                    "business_date": r["_d"],
                    "identity_key": r["_k"],
                    "market": market,
                    "job_id": task["id"],
                    "provider": source,
                    "extra": r["_extra"],
                    **{k: r.get(k) for k in col_names},
                }
                for r in payload_rows
            ],
            changes=changes,
            replace=source != "csv" and (ds in DERIVED or ds == "交易状态"),
        )

    # 同一日的完整名单可能有删除项。仅在名单或资金首页完整解析后替换。
    if source == "ths" and ds in (
        "同花顺行业成员",
        "同花顺概念成员",
        "同花顺板块目录",
        "同花顺行业资金首页",
        "同花顺概念资金首页",
    ):
        subjects = sorted({r["subject"] for r in payload_rows})
        db.execute(
            f"""DELETE FROM "{tbl}" WHERE market=%s AND business_date=%s
                AND provider='ths' AND subject=ANY(%s) AND NOT (identity_key=ANY(%s))""",
            (market, payload_rows[0]["_d"], subjects, [r["_k"] for r in payload_rows]),
        )

    recordset_defs = ", ".join(
        [
            "_k text",
            "_d date",
            "_s text",
            "_extra jsonb",
            *(f'"{c}" {t}' for c, t in cols),
        ]
    )
    insert_cols = ", ".join(
        [
            "market",
            "symbol",
            "business_date",
            "provider",
            "identity_key",
            "job_id",
            "updated_at",
            *(f'"{c}"' for c in col_names),
            "extra",
        ]
    )
    select_cols = ", ".join(
        [
            "%s",
            "r._s",
            "r._d",
            "%s",
            "r._k",
            "%s",
            "clock_timestamp()",
            *(f'r."{c}"' for c in col_names),
            "COALESCE(r._extra, '{}'::jsonb)",
        ]
    )
    # 当前快照缺失字段不继承旧统计，休市记录不能沿用旧时段。
    replace_row = (
        ds in ("指标", "资金分档", "指数", "龙虎榜", "席位", "指数成分权重")
        or ds.startswith("同花顺")
        or ds in ("行情快照", "日历", "市场汇总", "六类池")
        or (source != "csv" and ds in DERIVED)
    )
    values = {
        c: f'EXCLUDED."{c}"' if replace_row else f'COALESCE(EXCLUDED."{c}", "{tbl}"."{c}")'
        for c in col_names
    }
    values["extra"] = 'EXCLUDED.extra' if replace_row else f'"{tbl}".extra || EXCLUDED.extra'
    update_assigns = [
        "business_date = EXCLUDED.business_date",
        "provider = EXCLUDED.provider",
        "job_id = EXCLUDED.job_id",
        "updated_at = EXCLUDED.updated_at",
        *(f'"{c}" = {value}' for c, value in values.items()),
    ]
    lhs_compare = ", ".join(f'"{tbl}"."{c}"' for c in values)
    rhs_compare = ", ".join(values.values())
    if replace_row:
        lhs_compare += f', "{tbl}".provider'
        rhs_compare += ", EXCLUDED.provider"

    # 同时到达的任务由数据库在行锁内比较报价时间，允许同一时刻更正。
    freshness = ""
    if ds == "行情快照":
        freshness = 'AND EXCLUDED.quote_at >= quote_snapshot.quote_at'
    sql = f"""
        INSERT INTO "{tbl}" ({insert_cols})
        SELECT {select_cols}
        FROM jsonb_to_recordset(%s) AS r({recordset_defs})
        ON CONFLICT (market, identity_key) DO UPDATE SET
          {", ".join(update_assigns)}
        WHERE ({lhs_compare}) IS DISTINCT FROM ({rhs_compare}) {freshness}
    """
    if changes is not None:
        sql += " RETURNING symbol"
    result = db.execute(sql, (market, source, task["id"], Jsonb(payload_rows)))
    if changes is not None:
        for fact in result:
            changes[fact["symbol"]] = changes.get(fact["symbol"], 0) + 1
    if result.rowcount and ds in ("市场汇总", "六类池", "席位", "龙虎榜", "热榜", "事件索引"):
        # 与行情同一事务入队，历史回补只刷新已有的复盘，避免初次导入生成数年报告。
        dates = sorted({str(item["d"]) for item in rows})
        db.execute("""INSERT INTO review_pending (market,day)
            SELECT %s,d FROM unnest(%s::date[]) d WHERE d >= (now() AT TIME ZONE 'Asia/Shanghai')::date-7
              OR EXISTS (SELECT FROM review_snapshot WHERE market=%s AND day=d AND scope='lightweight')
            ORDER BY d ON CONFLICT(market,day) DO UPDATE SET updated_at=clock_timestamp()""",
            (market,dates,market))
    return result.rowcount


def _read_cursors(db, ds: str, market: str, symbols: list[str]) -> dict[str, tuple[date | None, date | None]]:
    keys = symbols or [""]
    rows = db.execute(
        """SELECT symbol, earliest_date, latest_date
           FROM sync_cursor
           WHERE dataset=%s AND market=%s AND symbol=ANY(%s)""",
        (ds, market, keys),
    ).fetchall()
    return {r["symbol"]: (r["earliest_date"], r["latest_date"]) for r in rows}


def _advance_cursors(
    db, ds: str, market: str, symbols: list[str], lo: date, hi: date
) -> None:
    keys = symbols or [""]
    db.execute(
        """INSERT INTO sync_cursor(dataset, market, symbol, earliest_date, latest_date, last_synced_at, covered_dates)
               SELECT %s, %s, code, %s, %s, clock_timestamp(), datemultirange(daterange(%s,%s,'[]')) FROM unnest(%s::text[]) AS t(code)
               ON CONFLICT (dataset, market, symbol) DO UPDATE SET
                 covered_dates = coalesce(sync_cursor.covered_dates,
                     CASE WHEN sync_cursor.earliest_date IS NOT NULL AND sync_cursor.latest_date IS NOT NULL
                       THEN datemultirange(daterange(sync_cursor.earliest_date,sync_cursor.latest_date,'[]'))
                       ELSE '{}'::datemultirange END) + excluded.covered_dates,
                 earliest_date = LEAST(sync_cursor.earliest_date, EXCLUDED.earliest_date),
                 latest_date = GREATEST(sync_cursor.latest_date, EXCLUDED.latest_date),
                 last_synced_at = clock_timestamp()""",
        (ds, market, lo, hi, lo, hi, sorted(set(keys))),
    )


def _event_windows(start: date, end: date, earliest: date | None, latest: date | None, mode=None, revision=0):
    """单次最多 31 天。先更新最近数据，向前补齐时从已有边界倒推，避免水位跨过缺口。"""
    step = timedelta(days=30)
    day = timedelta(days=1)
    if earliest is not None and latest is not None:
        lo = max(start, latest + timedelta(days=1-revision if mode else -7))
        while lo <= end:
            hi = min(end, lo + step)
            yield lo, hi
            lo = hi + day
        if mode == "incremental":
            return
        end = min(end, earliest - day)
    while start <= end:
        lo = max(start, end - step)
        yield lo, end
        end = lo - day


def _collect_events(cfg, task, progress, call, ds, markets, start, end, item, stock=None):
    """同水位市场共用聚合响应。每个完整日期段独立提交，异常时只重读未完成段及回看区间。"""
    symbols = [stock] if stock else []
    groups = {}
    with cfg.db() as db:
        guard(db, task, progress)
        for market in markets:
            if task.get("window_mode") == "history":
                missing = modes.missing(db, ds, market, symbols, start, end)
                for lo, hi in missing.get(stock or "", [(start, end)]):
                    groups.setdefault((lo, hi), []).append(market)
                continue
            bounds = (None, None) if task["payload"].get("force") else _read_cursors(
                db, ds, market, symbols
            ).get(stock or "", (None, None))
            groups.setdefault(bounds, []).append(market)

    segments = [
        (exchanges, lo, hi) for bounds, exchanges in groups.items()
        for lo, hi in (
            _event_windows(*bounds, None, None) if task.get("window_mode") == "history"
            else _event_windows(start, end, *bounds, task.get("window_mode"),
                                task["payload"].get("revisions", {}).get(ds, 0))
        )
    ]
    for exchanges, lo, hi in segments:
        batches = {m: {} for m in exchanges}
        for n, row in enumerate(events.collect(call, ds, exchanges, lo, hi, stock)):
            if n and n % 2000 == 0:
                with cfg.db() as db:
                    guard(db, task, progress)
            market = row["security_id"].split(".")[0]
            key, business, sid, body = normalize(ds, market, row)
            if not str(lo) <= business <= str(hi):
                raise ValueError("incomplete")
            batches[market][key] = {"k": key, "d": business, "s": sid, "b": body}
        written = 0
        with cfg.db() as db:
            guard(db, task, progress)
            for market, rows in batches.items():
                if rows:
                    written += store(db, task, ds, market, "eastmoney", list(rows.values()))
                _advance_cursors(db, ds, market, symbols, lo, hi)
            guard(db, task, progress)
        item["received"] += sum(len(rows) for rows in batches.values())
        item["written"] += written


def _tushare_indices(cfg, task, progress, call, market, start, end, item, auth):
    """指数逐代码提交。按上次覆盖截止日从旧到新补齐，避免小时限额总耗在同一代码。"""
    cursor = "指数:tushare_pro"
    codes = [code for _, code, _ in tushare.CORE_INDICES[market]]
    with cfg.db() as db:
        guard(db, task, progress)
        bounds = {} if task["payload"].get("force") else _read_cursors(db, cursor, market, codes)
        missing = modes.missing(db, cursor, market, codes, start, end) if task.get("window_mode") == "history" else {}
        if task.get("window_mode") in ("incremental", "history") and not task[
            "payload"
        ].get("force"):
            # 仅扣除日历明确休市的尾段，未知日期保留，不伪造指数实收水位。
            closed = {
                r["business_date"]
                for r in db.execute(
                    """SELECT business_date FROM trade_calendar WHERE market=%s
                   AND business_date BETWEEN %s AND %s AND NOT is_open""",
                    (market, start, end),
                )
            }
            while end in closed:
                end -= timedelta(days=1)
            if end < start:
                item["skipped"] = "market_closed"
                return
            missing = {
                code: [(lo, min(hi, end)) for lo, hi in gaps if lo <= end]
                for code, gaps in missing.items()
            }
    codes.sort(key=lambda code: bounds.get(code, (None, None))[1] or date.min)
    windows = []
    mode = task.get("window_mode")
    for code in codes:
        earliest, latest = bounds.get(code, (None, None))
        if mode:
            revision = task["payload"].get("revisions", {}).get("指数", 0)
            intervals = missing.get(code, modes.windows(mode, start, end, earliest, latest, revision))
            windows.extend((code, lo, hi) for lo, hi in intervals)
            continue
        if earliest and earliest <= start and latest and latest >= end:
            continue
        # 一次请求覆盖扩档缺口和最近七天。空响应、无最新数据均不能推进到请求截止日。
        lo = start if not earliest or earliest > start or not latest else max(start, latest - timedelta(days=7))
        windows.append((code, lo, end))
    for code, lo, hi in windows:
        batch = []
        for row in tushare.extract(call, "指数", market, [code], lo, hi, auth):
            key, day, sid, body = normalize("指数", market, row)
            batch.append({"k": key, "d": day, "s": sid, "b": body})
        if not batch:
            raise ValueError("incomplete")
        received_end = max(date.fromisoformat(r["d"]) for r in batch)
        with cfg.db() as db:
            guard(db, task, progress)
            written = store(db, task, "指数", market, "tushare_pro", batch)
            _advance_cursors(db, cursor, market, [code], lo, received_end)
            guard(db, task, progress)
        item["received"] += len(batch)
        item["written"] += written
    if not item["received"]:
        item["skipped"] = "covered"


class CollectionClient(httpx.Client):
    """只重放只读采集请求，重试前重新申请供应商时隙。"""

    def __init__(self, plan: dict, before_retry, heartbeat):
        super().__init__(timeout=8, follow_redirects=False)
        self.retries = plan.get("retries", 1)
        self.delay = plan.get("retry_delay", 2)
        self.before_retry = before_retry
        self.heartbeat = heartbeat

    def request(self, method: str, url, **kwargs) -> httpx.Response:
        """瞬时错误可重试，限流、拒绝访问和业务响应交由来源处理。"""
        for attempt in range(self.retries + 1):
            try:
                response = super().request(method, url, **kwargs)
            except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError):
                if attempt == self.retries:
                    raise
            else:
                if attempt == self.retries or response.status_code not in (408, 500, 502, 503, 504):
                    return response
                response.close()
            # 租约只有 30 秒，长等待分段检查取消和配置变化，不持有连接。
            remaining = min(60, self.delay * 2**attempt)
            while remaining > 5:
                time.sleep(5)
                remaining -= 5
                self.heartbeat()
            time.sleep(remaining)
            self.before_retry()
        raise RuntimeError("invalid_retry_count")


def _collect_snapshot(cfg, task, progress: int, call, day: date, item: dict, ds: str, source: str) -> None:
    """整个榜单跨市场同时发布，任一接口中断保留上次完整观测。"""
    markets = available_markets(source, ds)
    batches = {m: {} for m in markets}
    item.update(symbol=f"{'/'.join(markets)} · {ds}", observation_day=str(day))
    for row in feeds.ADAPTERS[source](call, ds, "", [], day, day, {}):
        market = row["security_id"].split(".")[0]
        key, business, sid, body = normalize(ds, market, row)
        if business != str(day) or market not in batches or key in batches[market]:
            raise ValueError("incomplete")
        batches[market][key] = {"k": key, "d": business, "s": sid, "b": body}
    if not any(batches.values()) or (ds == "历史成分" and not all(batches.values())):
        raise ValueError("incomplete")
    with cfg.db() as db:
        guard(db, task, progress)
        written = 0
        for market, rows in batches.items():
            # 同日更正只清除本来源不再返回的观测，不波及其他日期与人工导入。
            written += db.execute(
                f"""DELETE FROM "{table_name(ds)}"
                    WHERE market=%s AND business_date=%s AND provider=%s
                    AND NOT (identity_key=ANY(%s::text[]))""", (market, day, source, list(rows))
            ).rowcount
            written += store(db, task, ds, market, source, list(rows.values()))
        guard(db, task, progress)
    item.update(received=sum(map(len, batches.values())), written=written)


def _closing_batch(cfg, task, progress, fetcher, call, members, end, recurring, *, snapshot_rows=None):
    """每批只提交已校验的证券，返回逐股结果。空缺交回原循环，不推进水位。"""
    ds = task["dataset"]
    source = task["vendor"]
    market = members[0][:2]
    with cfg.db() as db:
        guard(db, task, progress)
        wanted = [s for s in closing.needed(db, ds, members, end, recurring)
                  if s not in task.get("close_skips", {})]
    outcomes = {s: {"skipped": "covered"} for s in members if s not in wanted}
    if not wanted or (snapshot_rows is None and len(wanted) < 2 and not task["payload"].get("initialize")):
        return outcomes
    snapshot = ds == "交易状态" and task["payload"].get("initialize")
    window = fetcher.transform_query(
        source, ds, market, wanted, end - timedelta(days=7) if snapshot else end, end,
    )
    accepted = {}
    invalid = set()
    try:
        incoming = (
            (r for s in wanted if snapshot_rows.get(s) for r in (snapshot_rows[s] if ds == "资金分档" else [snapshot_rows[s]]))
            if snapshot_rows is not None
            else fetcher.extract_data(window, call, cfg.inbox, {"closing_batch": True})
        )
        for row in incoming:
            symbol = row.get("security_id")
            if symbol not in wanted:
                raise ValueError("identity")
            try:
                fact = fetcher.transform_data(window, row)
            except (ArithmeticError, KeyError, TypeError, ValueError):
                invalid.add(symbol)
                continue
            if fact is not None:
                accepted.setdefault(symbol, []).append(
                    {"k": fact.key, "d": fact.business, "s": symbol, "b": fact.body}
                )
    except (ValueError, KeyError, IndexError, TypeError, ArithmeticError, httpx.HTTPError, SourceError) as exc:
        # 身份冲突和权限拒绝沿用原策略，禁止通过备用入口绕过。
        forbidden = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (401, 403)
        reason = "network_error" if isinstance(exc, httpx.HTTPError) else "invalid_response"
        if str(exc) in {"identity", "rate_limited"}:
            reason = str(exc)
        for symbol in wanted:
            outcomes[symbol] = {"attempts": [{"provider": source, "error": reason, "batch": True}]}
            if forbidden or reason == "identity":
                outcomes[symbol]["error"] = reason
        return outcomes
    valid = {}
    for symbol in wanted:
        rows = accepted.get(symbol, [])
        expected = 5 if ds == "资金分档" else 1
        if symbol in invalid or len(rows) != expected or len({r["k"] for r in rows}) != expected:
            outcomes[symbol] = {"attempts": [{"provider": source, "error": "incomplete", "batch": True}]}
        else:
            valid[symbol] = rows
    if valid:
        batch = [row for rows in valid.values() for row in rows]
        changes = {}
        with cfg.db() as db:
            guard(db, task, progress)
            if ds == "日线":
                store_daily(db, task, market, source, batch, changes=changes)
            else:
                store(db, task, ds, market, source, batch, changes=changes)
            if snapshot:
                # 休市日只记录实际报价日，不能为未返回的日期推进水位。
                by_day = {}
                for symbol, rows in valid.items():
                    by_day.setdefault(date.fromisoformat(rows[0]["d"]), []).append(symbol)
                for business, symbols in by_day.items():
                    _advance_cursors(db, ds, market, symbols, business, business)
            else:
                cursor = "复权因子:tushare_adj_factor" if ds == "复权因子" and source == tushare.PROVIDER else ds
                _advance_cursors(db, cursor, market, list(valid), end, end)
            guard(db, task, progress)
        task["dataset_tracker"].log("批量更新成功", source, received=len(batch), written=sum(changes.values()))
        for symbol, rows in valid.items():
            outcomes[symbol] = {
                "received": len(rows), "written": changes.get(symbol, 0),
                "attempts": [{"provider": source, "error": None, "batch": True}],
            }
    return outcomes


def _preferred_close(cfg, task, progress, fetcher, call, members, end, recurring, snapshots):
    """同任务跨交易所复用一个日期响应。失败也缓存，避免按批重复消耗额度。"""
    ds = task["dataset"]
    provider = tushare.PROVIDER
    key = ds, end
    if recurring and ds in ("日线","估值","资金分档"):
        with cfg.db() as db:
            guard(db, task, progress)
            if not any(s not in task.get("close_skips", {})
                       for s in closing.needed(db, ds, members, end, True)):
                return {s: {"attempts": [], "skipped": "covered"} for s in members}
    if key not in snapshots:
        try:
            with cfg.db() as db:
                guard(db, task, progress)
                token = licensed.credential(db, cfg, provider)
            snapshots[key] = tushare.snapshot(call, token, ds, end)
        except Stopped:
            raise
        except (ValueError, KeyError, TypeError, IndexError, ArithmeticError, httpx.HTTPError, SourceError) as exc:
            if isinstance(exc, tushare.Limited):
                with cfg.db() as db:
                    cooldown(db, tushare.pace_key(provider, ds), exc.seconds)
            snapshots[key] = _adapter_error(exc)
    rows = snapshots[key]
    if isinstance(rows, str):
        return {s: {"attempts": [{"provider": provider, "error": rows, "batch": True}],
                    **({"error": rows} if rows == "identity" else {})} for s in members}
    return _closing_batch(cfg, task, progress, fetcher, call, members, end, recurring,
                          snapshot_rows=rows)


def _adapter_error(exc: Exception) -> str:
    """批量和单股请求共用错误白名单，不在任务结果暴露外部正文。"""
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (401, 403):
        return "source_rejected"
    return (
        str(exc)
        if isinstance(exc, (ValueError, SourceError))
        and str(exc)
        in {
            "credential_missing", "credential_invalid", "source_rejected",
            "unsupported_source",
            "rate_limited",
            "no_data",
            "missing_file",
            "invalid_batch",
            "missing_date",
            "identity",
            "missing_field",
            "invalid_bar",
            "invalid_period",
            "calendar_out_of_range",
            "incomplete",
        }
        else "network_error"
        if isinstance(
            exc, (httpx.HTTPError, ConnectionError, TimeoutError)
        )
        else "invalid_response"
    )


def _status_days(cfg, task, market, members, start, end):
    """按上市日裁剪历史。缺少本地日历时只补查一次区间，不按股票猜测开市日。"""
    with cfg.db() as db:
        guard(db, task, 0)
        listings = {
            r["symbol"]: max(start, r["list_date"] or start)
            for r in db.execute(
                "SELECT symbol,list_date FROM a_share WHERE symbol=ANY(%s)", (members,)
            )
        }
        first = min(listings.values(), default=start)
        calendar = {
            r["business_date"]: r["is_open"]
            for r in db.execute(
                """SELECT business_date,is_open FROM trade_calendar
                   WHERE market=%s AND business_date BETWEEN %s AND %s AND is_open IS NOT NULL""",
                (market, first, end),
            )
        }
    if len(calendar) < (end - first).days + 1:
        def authorize(_):
            gate(cfg, task, 0, "baostock")
        for row in feeds.baostock(authorize, "日历", market, [], first, end, {}):
            calendar.setdefault(date.fromisoformat(row["calendar_date"]), row["is_open"])
        if len(calendar) < (end - first).days + 1:
            raise ValueError("incomplete")
    # 同一任务的日线也使用刚核实的开休市日，不给休市日另发空窗口。
    task.setdefault("status_calendars", {})[market] = calendar
    return listings, sorted(day for day, opened in calendar.items() if opened)


def _prepare_status(cfg, task, parts, source, start, end):
    """冻结沪深待补日期位图，按同一交易日合并两个市场。腾讯只处理快照。"""
    covered, pending, batches, masks, errors = [], [], {}, {}, {}
    row = task["dataset_tracker"].rows["交易状态", None]
    prior = row.get("restored", 0)
    all_days = 0
    offset = 0
    while offset < len(parts) and parts[offset][0] == "交易状态":
        market = parts[offset][1]
        stop = offset + 1
        while stop < len(parts) and parts[stop][:2] == ("交易状态", market):
            stop += 1
        block = parts[offset:stop]
        members = [p[3] for p in block]
        preferred = candidates(source, "交易状态", market)[0]
        row.update(checking=offset, restored=prior + len(covered), skipped=prior + len(covered))
        if preferred == "baostock":
            with cfg.db() as db:
                allowed = sources.allowed(db, preferred, "交易状态")
            task.update(dataset="交易状态", vendor=preferred)
            try:
                if not allowed:
                    raise ValueError("source_disabled")
                listings, days = _status_days(cfg, task, market, members, start, end)
            except Stopped:
                raise
            except Exception as exc:  # noqa: BLE001 -- 日历不可用时禁止降级为逐股查询
                errors.update(dict.fromkeys(members, _adapter_error(exc) if allowed else "source_disabled"))
                pending.extend(block)
                offset = stop
                continue
            finally:
                task.pop("vendor", None)
            # 每股一个整数，避免五年全市场计划在内存展开数百万个证券日期对。
            open_mask = sum(1 << (d - start).days for d in days)
            all_days |= open_mask
        for pos in range(0, len(block), status_history.MAX_SYMBOLS):
            group = block[pos:pos + status_history.MAX_SYMBOLS]
            symbols = [p[3] for p in group]
            row.update(checking=offset + pos, restored=prior + len(covered), skipped=prior + len(covered))
            with cfg.db() as db:
                guard(db, task, int(len(covered) * 100 / len(parts)))
                if preferred == "tencent":
                    done = closing.covered_status(db, symbols, preferred, start, end, True)
                else:
                    present = stock_tracking.bounds(db, "交易状态", symbols)
                    done = set()
                    for symbol in symbols:
                        first = listings.get(symbol, start)
                        need = open_mask & (-1 << (first - start).days)
                        need = stock_tracking.trim(need, start, present.get(symbol))
                        if need:
                            masks[symbol] = need
                        else:
                            done.add(symbol)
            for part in group:
                (covered if part[3] in done else pending).append(part)
        offset = stop
    row.pop("checking")
    row.update(restored=prior + len(covered), skipped=prior)
    if all_days:
        row["days_total"] = all_days.bit_count()
    parts[:offset] = covered + pending
    index = len(covered)
    while index < offset:
        stop = closing.block_end(parts, index, offset)
        if candidates(source, "交易状态", parts[index][1])[0] == "tencent":
            batches[index] = [p[3] for p in parts[index:stop]]
        index = stop
    return len(covered), batches, masks, errors


def _status_history(cfg, task, progress, masks, start):
    """每个缺失开市日只请求一次全市场，限量合并同一年度的写入，中断后只跳过已提交日期。"""
    source, ds = "baostock", "交易状态"
    outcomes = {
        s: {
            "received": 0,
            "written": 0,
            "attempts": [{"provider": source, "batch": True, "error": None}],
        }
        for s in masks
    }
    remaining = 0
    for mask in masks.values():
        remaining |= mask
    tracker = task["dataset_tracker"]
    total = tracker.row["days_total"]
    completed = total - remaining.bit_count()
    pending = {}
    buffered = rows = ready = 0

    def flush():
        tracker.writing = True
        try:
            status_history.commit_rows(
                cfg,
                task,
                progress,
                pending,
                outcomes,
                guard=guard,
                store=store,
                ready=ready,
            )
        except duckdb.OutOfMemoryException:
            # 单只仍无法写入，保留已提交分片的计数，停止继续申请内存。
            for symbol, mask in masks.items():
                if symbol in pending or mask & remaining:
                    outcomes[symbol]["error"] = "status_memory_limit"
            pending.clear()
            return False
        finally:
            tracker.writing = False
            tracker.row.pop("batch_done", None)
        return True

    while remaining:
        bit = remaining & -remaining
        day = start + timedelta(days=bit.bit_length() - 1)
        wanted = {s for s, mask in masks.items() if mask & bit}
        tracker.request(source, {"trade_date":day})
        tracker.row.update(
            batch_size=len(wanted),
            status_day=str(day),
            days_done=completed,
            days_total=total,
        )
        tracker.next_update = 0
        records = {}
        try:

            def authorize(_):
                gate(cfg, task, progress, source)

            for row in feeds.baostock(
                authorize, "全市场交易状态", "", [], day, day, {}
            ):
                symbol = row["security_id"]
                if symbol not in wanted:
                    continue
                if symbol in records or row["trade_date"] != str(day):
                    raise ValueError("identity")
                key, business, sid, body = normalize(ds, symbol[:2], row)
                records[symbol] = {"k": key, "d": business, "s": sid, "b": body}
        except Stopped:
            raise
        except Exception as exc:  # noqa: BLE001 -- 拒绝、断线和错股均停止后续日期，不展开逐股请求
            for symbol, mask in masks.items():
                if mask & remaining:
                    outcomes[symbol]["error"] = _adapter_error(exc)
            break
        if not records:
            for symbol, mask in masks.items():
                if mask & remaining:
                    outcomes[symbol]["error"] = "no_data"
            break
        for symbol in wanted:
            if symbol in records:
                pending.setdefault(symbol, []).append((day, records[symbol]))
            else:
                outcomes[symbol]["error"] = "incomplete"
        buffered += 1
        rows += len(records)
        if len(records) == len(wanted):
            ready += 1
        remaining ^= bit
        # 小范围仍逐日落盘。大范围将同年度连续日期写入同一文件，防止每天重写几千个分区。
        next_year = (
            remaining
            and (start + timedelta(days=(remaining & -remaining).bit_length() - 1)).year
            != day.year
        )
        if (
            len(masks) <= status_history.MAX_SYMBOLS
            or next_year
            or buffered >= status_history.MAX_DAYS
            or rows >= status_history.MAX_ROWS
        ):
            if not flush():
                break
            completed += ready
            buffered = rows = ready = 0
    if pending:
        flush()
    for result in outcomes.values():
        result["attempts"][0]["error"] = result.get("error")
    return outcomes


def run(cfg, task):
    """一个子项失败不覆盖其他子项，按 sync_cursor 水位增量拉取并无版本直更落库。"""
    plan = task["payload"]["selection"]
    retry = task["payload"].get("retry")
    backoff = task["backoff"] = reliability.Backoff()
    if not reliability.has_space(cfg):
        reliability.stop_for_space(cfg, task)
        return
    source = ""
    end = datetime.fromisoformat(task["payload"]["end"]).date()
    fetcher = Fetcher(normalize)
    start = start_date(end, plan["years"])
    results = []
    cache = {"targets": plan.get("targets", {})}
    # 凭据只在本次执行中复用，不进入任务载荷、进度或通用适配器缓存。
    auth = {}

    def call(url, **kwargs):
        body = kwargs.get("json") or {}
        params = body.get("params") or kwargs.get("params") or {}
        if tracker.item is not None:
            tracker.request(source, params)
        gate(cfg, task, progress, source)
        if url is None:
            return None
        response = client.request("POST" if "data" in kwargs or "json" in kwargs else "GET", url, **kwargs)
        if response.status_code == 429:
            wait = retry_seconds(response.headers.get("Retry-After"))
            with cfg.db() as db:
                cooldown(db, tushare.pace_key(source, task["dataset"], task.get("market")), wait)
            raise ValueError("rate_limited")
        response.raise_for_status()
        if body.get("api_name"):
            data = response.json().get("data") or {}
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                tracker.log("返回", source, received=len(data["items"]))
        return response

    wide = task.get("schedule_code") == "universe"
    quotes = task.get("schedule_code") == "quotes"
    single = bool(task["payload"].get("stock_symbol") or task["payload"].get("selected_members"))
    mode = task["payload"].get("operation")
    force = (single or mode == "force") and task["payload"].get("force", False)
    checkpoint = max(task["payload"].get("checkpoint", 0), task.get("saved_unit") or 0)
    if single:
        # 单股与全市场的收盘数据使用相同的截止日。盘中快照仍使用执行日期。
        gap_end = date.fromisoformat(task["payload"]["daily_end"])
        gap_start = start_date(gap_end, plan["years"])
    watch_symbols = (
        task["payload"].get("market_symbols" if wide or quotes else "watchlist_symbols") or []
    )
    initialize = task["payload"].get("initialize", False)
    recurring = wide and not initialize and (
        mode in ("history", "incremental") or task["payload"].get("scheduled_resume")
        or task.get("trigger_type") == "scheduled" or bool(retry and retry["recurring"])
    )
    if wide and task["payload"].get("fill"):
        gap_start, gap_end = start, end
    if task["payload"].get("fill") == "日线" and not wide:
        gap_end = date.fromisoformat(task["payload"]["daily_end"])
        gap_start = start_date(gap_end, plan["years"])
    if wide and not initialize and not mode:
        start = end
    repair = task["payload"].get("repair")
    snapshot = task["payload"].get("snapshot")
    if task["payload"].get("member_day"):
        # 兼容升级前已排队的单日成分任务。
        snapshot = {"dataset": "历史成分", "day": task["payload"]["member_day"]}
    batch_repairs = task["payload"].get("repairs")
    if batch_repairs:
        targets = [("日线", r["symbol"][:2], [r["symbol"]]) for r in batch_repairs]
    elif snapshot:
        targets = [(snapshot["dataset"], "SH", [])]
    elif repair:
        # 保留原计划用于 guard 对比，执行范围只取已校验的一股一天。
        stock = repair["symbol"]
        targets = [("日线", stock.split(".")[0], [stock])]
    else:
        if "resolved" in task["payload"]:
            targets = task["payload"]["resolved"]
        else:
            targets = recovery.restrict(resolve_targets(plan, watch_symbols), retry)
        if fill := task["payload"].get("fill"):
            targets = [t for t in targets if t[0] == fill]
    parts = []
    event_markets: dict[str, list[str]] = {}
    # 同一计划先完成日线，再按证券分别计算，避免缺失输入被其他股票掩盖。
    # 先取得当日停牌状态，再决定是否需要日线。成员按小批次独立提交。
    ths_names = {}
    for ds, m, syms in sorted(
        targets,
        key=lambda t: -1 if (wide or single) and t[0] == "交易状态" else int(t[0] in DERIVED),
    ):
        if quotes or (ds == "行情快照" and plan["source"] != "csv" and not single):
            size = 1 if m == "HK" else feeds.QUOTE_BATCH_SIZE
            for offset in range(0, len(syms), size):
                parts.append((ds, m, syms[offset : offset + size], None))
            continue
        provider = plan.get("rules", {}).get(ds, {}).get("source") or plan["source"]
        if ds in universe.THS_KINDS and provider in ("auto", "ths"):
            # 同花顺按名称独立提交，某个板块分页失败不影响同批其他已确认的板块。
            kind = universe.THS_KINDS[ds]
            names = task["payload"].get("member_targets", {}).get(
                ds, plan.get("targets", {}).get(kind, DEFAULTS[kind])
            )
            if not names:
                results.append({
                    "symbol": f"{m} · {ds}", "dataset": ds, "market": m,
                    "mode": "collection", "years": plan["years"], "written": 0,
                    "received": 0, "attempts": [], "error": "directory_unavailable",
                })
                continue
            if retry:
                failed = retry["scope"][ds].get(m, [])
                if "*" not in failed:
                    names = [n for n in names if n in failed]
            for name in names:
                ths_names[len(parts)] = name
                parts.append((ds, m, [], None))
            continue
        # 公共快照请求覆盖多个市场，统一提交。
        if ds in ("历史成分", "六类池") and plan["source"] != "csv" and m != "SH":
            continue
        if syms and plan["source"] != "csv":
            # 固定来源也须逐股确认；其他股票有返回不能替缺失证券推进水位。
            parts.extend((ds, m, [s], s) for s in syms)
            continue
        if ds in events.REPORTS and (
            plan.get("rules", {}).get(ds, {}).get("source") or plan["source"]
        ) in ("auto", "eastmoney"):
            exchanges = event_markets.setdefault(ds, [])
            exchanges.append(m)
            if len(exchanges) > 1:
                continue
        parts.append((ds, m, syms, None))
    # 旧任务的序号包含两轮，升级后仅按实收恢复，不能套用旧序号。
    if recurring and not task["payload"].get("unified_window"):
        checkpoint = 0
        task.pop("resume_progress", None)
    scheduled_days = {"日线", "估值", "资金分档", "交易状态"}
    if wide and task["payload"].get("daily_first") and not repair and not batch_repairs:
        fresh = set(task["payload"]["daily_first"])
        slots = [i for i, part in enumerate(parts) if part[0] == "日线"]
        ordered = sorted((parts[i] for i in slots), key=lambda part: part[3] not in fresh)
        for slot, part in zip(slots, ordered, strict=True):
            parts[slot] = part
    if not parts and not results:
        results.append(
            {
                "symbol": "watchlist",
                "mode": "collection",
                "years": plan["years"],
                "written": 0,
                "received": 0,
                "attempts": [],
                "error": "empty_watchlist",
            }
        )
    def before_retry():
        item["retries"] = item.get("retries", 0) + 1
        gate(cfg, task, progress, source)

    def heartbeat():
        with cfg.db() as db:
            guard(db, task, progress)

    cache["heartbeat"] = heartbeat

    def fetch_scope(dataset):
        """可选的批量补充沿用来源授权和节流。来源故障仍走原始补缺。"""
        with cfg.db() as db:
            if not sources.allowed(db, "baostock", dataset):
                return []
        task.update(vendor="baostock", dataset=dataset)
        try:
            request = "全市场交易状态" if dataset == "交易状态" else dataset
            return list(feeds.baostock(lambda _: gate(cfg, task, progress, "baostock"),
                                       request, "", [], end, end, cache))
        except (ValueError, KeyError, OSError, subprocess.SubprocessError, SourceError):
            return []
        finally:
            task["dataset"] = ds
            task.pop("vendor", None)

    exclusions = None
    policies = task["payload"].get("stock_policies", {})
    checks = preflight.Preflight(parts, ths_names)
    tracker = task["dataset_tracker"] = DatasetProgress(parts)
    tracker.restore(task.get("resume_progress"))
    carried = tracker.carried
    remaining_carried = len(carried)
    status_missing = {}
    restoring = wide and initialize and not force and plan["source"] != "csv" and ("交易状态", None) in tracker.rows
    restored, status_batches, status_masks, status_errors = 0, {}, {}, {}
    if restoring:
        # 旧初始化按实收重排状态前缀，前缀内的序号无法跨轮复用。
        if checkpoint <= tracker.rows["交易状态", None]["total"]:
            checkpoint = 0
        try:
            restored, status_batches, status_masks, status_errors = _prepare_status(
                cfg, task, parts, plan["source"], start, end,
            )
        except duckdb.OutOfMemoryException:
            row = tracker.rows["交易状态", None]
            row.pop("checking", None)
            row.update(restored=0, skipped=0)
            status_errors = {
                s: "status_memory_limit" for ds, _, _, s in parts if ds == "交易状态"
            }
        except Stopped:
            return
    batches = {}
    if wide and not initialize and not repair and not batch_repairs and not snapshot:
        # 稀疏项不属于批量白名单，有较早缺口的证券在执行时退出截面批次。
        batches = closing.groups(parts, plan["source"], len(parts))
        if carried:
            # 断点可能位于一个批次中间。重新定位首个待办，避免剩余证券退化为逐股出站。
            for i, group in list(batches.items()):
                pending = [(i + j, sym) for j, sym in enumerate(group) if i + j not in carried]
                del batches[i]
                if len(pending) > 1:
                    batches[pending[0][0]] = [sym for _, sym in pending]
    resume_status = wide and not force and (
        initialize or recurring or task["payload"].get("resume_status") or task.get("generation", 1) > 1
    )
    status_until = 0
    status_outcomes = None
    status_done = set()
    offline_batches = set()
    history_until = 0
    cutoff_only = set()
    history_covered = set()
    date_plans = {}
    daily_plan = None
    daily_indices = [i for i,p in enumerate(parts) if p[0]=="日线" and p[3]
                     and (initialize or recurring) and i>=checkpoint and i not in carried]
    fast_start = daily_indices[0] if (
        wide and len(daily_indices)>=daily_history.MINIMUM and not force and not retry
        and plan["source"]=="auto" and mode!="incremental" and "日线" not in task["payload"].get("revisions",{})
    ) else None
    outcomes = {}
    snapshots = {}
    # 自选估值和复权因子常只有每小时一次额度，先跨市场取得当日，再补历史。
    multis = {ds for ds in ("估值", "复权因子") if sum(
        1 for part in parts if part[0] == ds and part[3]
    ) > 1}
    ts_unavailable = {}
    with cfg.db() as db:
        configured = tushare.enabled(db)
    with CollectionClient(plan, before_retry, heartbeat) as client:
        for index, (ds, market, symbols, symbol) in enumerate(parts):
            if index and index % 50 == 0 and not reliability.has_space(cfg):
                reliability.stop_for_space(cfg, task)
                return
            if batch_repairs:
                # 任务内按单日复用修复路径，数据库中的冻结列表保持不变。
                repair = task["payload"]["repair"] = batch_repairs[index]
            task.pop("vendor", None)
            task["dataset"] = ds
            overrides = task["payload"].get("revisions", {})
            mode = task["payload"].get("operation") or ("incremental" if ds in overrides else None)
            task["window_mode"] = mode
            revision = overrides.get(ds, 0)
            # 分钟及逐笔水位精度为日，当日仍会产生新记录。
            if mode in ("history", "incremental") and ds in ("分钟", "港股分钟", "逐笔成交"):
                revision = max(1, revision)
            cache.update(operation=mode, revision=revision)
            task["market"] = market
            if task["payload"].get("recovery_members"):
                task["recovery_batch"] = symbols
            if "quote_members" in task["payload"]:
                task["quote_batch"] = symbols
            if task["payload"].get("resolved"):
                original = task["payload"]["selection"]
                rule = original["rules"].get(ds, {})
                plan = {
                    **original,
                    "source": rule.get("source") or original["source"],
                    "years": rule.get("years") or original["years"],
                }
                start = start_date(end, plan["years"])
                gap_end = date.fromisoformat(task["payload"]["daily_end"])
                gap_start = start_date(gap_end, plan["years"])
            if policies:
                policy = policies[ds]
                plan = {**task["payload"]["selection"], **policy}
                task["payload"]["rate"] = policy["rate"]
                client.retries, client.delay = policy["retries"], policy["retry_delay"]
                start = start_date(end, plan["years"])
                gap_start = start_date(gap_end, plan["years"])
            progress = int(index * 100 / len(parts)) if restoring else 10 + int((index + remaining_carried) * 85 / len(parts))
            item = {
                "symbol": symbol or f"{'/'.join(event_markets.get(ds, [market]))} · {ds}",
                "mode": "collection",
                "dataset": ds,
                "market": market,
                "years": plan["years"],
                "written": 0,
                "received": 0,
                "attempts": [],
            }
            windowed = recurring and ds in scheduled_days
            api = tushare.interface(ds, market)
            prefer = (
                configured and ds not in EASTMONEY_ROUTES and plan["source"] == "auto" and api
                and market in tushare.MARKETS[ds].split() and time.monotonic() >= ts_unavailable.get(api, 0)
            )
            bulk = (
                prefer and wide and not initialize and not repair
                and not batch_repairs and not snapshot and ds in tushare.BULK
                and not revision and not (recurring and ds == "复权因子")
            )
            if wide and recurring:
                start = start_date(end, plan["years"]) if mode else end
            if mode:
                gap_end = date.fromisoformat(task["payload"]["daily_end"])
                gap_start = start_date(gap_end, plan["years"])
            if recurring:
                gap_start = start_date(end, plan["years"]) if windowed else end
                gap_end = end
                if revision and windowed:
                    gap_start = max(gap_start, end - timedelta(days=revision-1))
            if ds == "行情快照" and not symbol and symbols and plan["source"] != "csv":
                item["requested_symbols"] = symbols
                item["symbol"] = f"{market} · {symbols[0]} 等 {len(symbols)} 只"
            results.append(item)
            cache["targets"] = plan.get("targets", {})
            if index in ths_names:
                name = ths_names[index]
                item["members"] = [name]
                item["symbol"] = f"同花顺 · {name}"
                cache["targets"] = {universe.THS_KINDS[ds]: [name]}
            if index in carried:
                tracker.finish()
                remaining_carried -= 1
                if tracker.checkpoint == index:
                    tracker.checkpoint += 1
                item["skipped"] = "resumed"
                continue
            tracker.begin(index, item)
            if index < max(restored, checkpoint):
                item["skipped"] = "covered"
                continue
            if (
                not force
                and not single
                and not repair
                and not batch_repairs
                and not snapshot
                and not revision
                and not task["payload"].get("rebuild_technical")
            ):
                check_end = (
                    date.fromisoformat(task["payload"].get("daily_end") or str(end))
                    if ds in DERIVED
                    else end
                )
                try:
                    reason = checks.check(
                        cfg,
                        task,
                        index,
                        start,
                        check_end,
                        plan["source"],
                        guard,
                        progress,
                    )
                except Stopped:
                    return
                if reason:
                    item["skipped"] = reason
                    continue
            if restoring and index == restored:
                tracker.next_update = 0
                try:
                    with cfg.db() as db:
                        guard(db, task, progress)
                except Stopped:
                    item["error"] = "scope_changed"
                    break
            task.pop("daily_ranges", None)
            if (recurring and mode == "history" and ds == "交易状态"
                    and candidates(plan["source"], ds, market)[:1] == ["baostock"]):
                # 按日期共用沪深响应。仅在副本上重排，保持续采序号稳定。
                if status_outcomes is None:
                    group = [p for i, p in enumerate(parts[index:], index)
                             if i not in carried and p[0] == ds and candidates(plan["source"], ds, p[1])[:1] == ["baostock"]]
                    try:
                        _, _, masks, errors = _prepare_status(
                            cfg, task, group, "baostock", gap_start, gap_end,
                        )
                        task["vendor"] = "baostock"
                        completed = _status_history(cfg, task, progress, masks, gap_start) if masks else {}
                        for stock, error in errors.items():
                            completed[stock] = {"error": error, "attempts": [{"provider": "baostock", "error": error}]}
                        status_outcomes = completed
                    except duckdb.OutOfMemoryException:
                        tracker.row.pop("checking", None)
                        tracker.row.update(restored=0, skipped=0)
                        status_outcomes = {
                            p[3]: {"error": "status_memory_limit"} for p in group
                        }
                    except Stopped:
                        return
                    finally:
                        task.pop("vendor", None)
                        for key in status_history.LIVE_FIELDS:
                            tracker.row.pop(key, None)
                item.update(status_outcomes.pop(symbol, {"skipped": "covered"}))
                continue
            current_close = (
                wide and recurring and not revision and not force
                and ds in ("日线", "估值", "资金分档") and plan["source"] == "auto"
            )
            if exclusions is None and (current_close or index == fast_start):
                try:
                    task["listing_bounds"], exclusions = closing.eligibility(
                        cfg, watch_symbols, end, fetch_scope, current_close
                    )
                except Stopped:
                    return
            task["close_skips"] = exclusions if current_close else {}
            if current_close and "unknown_listing" not in tracker.row:
                tracker.row["unknown_listing"] = sum(
                    not task["listing_bounds"].get(s, (None,))[0] for s in watch_symbols
                )
            metric_ranges = None
            if (prefer and mode == "history" and not revision and not force and not retry
                    and ds in ("资金分档","估值","复权因子") and symbol and task["payload"].get("unit_dataset")):
                if ds not in date_plans:
                    source = task["vendor"] = tushare.PROVIDER
                    try:
                        date_plans[ds] = stock_dates.collect(
                            cfg,task,progress,call,[p[3] for j,p in enumerate(parts) if p[0]==ds and p[3]
                            and j>=index and j not in carried],gap_start,gap_end,guard,fetcher,store)
                    except Stopped:
                        return
                    except ValueError as exc:
                        if str(exc)!="identity":
                            raise
                        item["error"]="identity"
                        break
                    finally:
                        task.pop("vendor",None)
                if symbol in date_plans[ds]:
                    mask, count, changed, opened = date_plans[ds][symbol]
                    if count:
                        item.update(received=count,written=changed)
                        item["attempts"].append({"provider":tushare.PROVIDER,"batch":True,"error":None})
                    if not mask:
                        if not count:
                            item["skipped"]="covered"
                        continue
                    metric_ranges = daily_history.ranges(mask,gap_start,opened)
                    bulk = False
                    batches.pop(index,None)
                    windowed = False
            if index == fast_start:
                source = tushare.PROVIDER
                try:
                    token = None
                    if configured:
                        with cfg.db() as db:
                            guard(db,task,progress)
                            try:
                                token = licensed.credential(db,cfg,source)
                            except ValueError:
                                pass
                    daily_first = gap_start if windowed else start
                    daily_last = gap_end if windowed else end
                    daily_plan = daily_history.prepare(
                        cfg,task,progress,call,token,[parts[i][3] for i in daily_indices],
                        daily_first,daily_last,guard,normalize,store_daily,
                    )
                    tracker.next_update=0
                except Stopped:
                    return
                except ValueError as exc:
                    if str(exc)!="identity":
                        raise
                    item["error"]="identity"
                    break
            planned = daily_plan is not None and ds=="日线" and symbol in daily_plan[0]
            if planned:
                needs,open_days,changes,received,attempted=daily_plan
                if received[symbol]:
                    item.update(written=changes[symbol],received=received[symbol])
                    item["attempts"].append({"provider":tushare.PROVIDER,"batch":True,"error":None})
                if not needs[symbol]:
                    if not received[symbol]:
                        item["skipped"]="covered"
                    continue
                if not (needs[symbol] & ~attempted.get(symbol, 0)):
                    prefer=False
                task["daily_ranges"]=daily_history.ranges(needs[symbol],daily_first,open_days[market])
            if windowed and ds != "交易状态":
                if index >= history_until:
                    cutoff_only.clear()
                    history_until = closing.block_end(parts, index, len(parts))
                    members = [part[3] for part in parts[index:history_until]]
                    history_covered = set()
                    if planned:
                        # 日期批量入库已修改缺口位图。仅剩截止日且没有部分写入时才可直接结算截面。
                        last_bit = 1 << (daily_last - daily_first).days
                        cutoff_only.update(s for s in members if needs.get(s) == last_bit and not received[s])
                    elif not revision:
                        try:
                            with cfg.db() as db:
                                guard(db, task, progress)
                                history_covered = closing.covered_history(
                                    db, ds, members, gap_start, gap_end, incremental=mode == "incremental",
                                    cutoff_only=cutoff_only, tracked=True,
                                    calendar=task.get("status_calendars", {}).get(market) if ds == "日线" else None,
                                )
                        except Stopped:
                            item["error"] = "scope_changed"
                            break
                    # 截面请求只可结算仅缺截止日的证券，其他证券走完整缺口区间。
                    if candidates(plan["source"], ds, market)[:1] == [closing.PROVIDERS.get(ds)]:
                        for pos in range(index, history_until):
                            batches.pop(pos, None)
                        pending = [i for i in range(index, history_until)
                                   if i not in carried and parts[i][3] in cutoff_only]
                        if len(pending) > 1:
                            batches[pending[0]] = [parts[i][3] for i in pending]
                bulk = bulk and prefer and symbol in cutoff_only
                if symbol in history_covered:
                    item["skipped"] = "covered"
                    continue
            # 先用公共区间批查，再裁剪单股，避免首只证券缩短整批的检查范围。
            if windowed and ds in ("日线", "估值", "资金分档") and not revision:
                lo, hi = task.get("listing_bounds", {}).get(symbol, (None, None))
                if lo:
                    gap_start = max(gap_start, lo)
                if hi:
                    gap_end = min(gap_end, hi - timedelta(days=1))
                if symbol in task["close_skips"] and symbol not in cutoff_only:
                    gap_end = min(gap_end, end - timedelta(days=1))
                if gap_start > gap_end:
                    item["skipped"] = "covered"
                    continue
            if ds == "交易状态" and symbol in status_errors:
                item["error"] = status_errors[symbol]
                item["attempts"].append({"provider": "baostock", "error": item["error"]})
                continue
            if ds == "交易状态" and symbol in status_masks and symbol not in outcomes:
                task["vendor"] = "baostock"
                try:
                    outcomes.update(_status_history(cfg, task, progress, status_masks, start))
                except duckdb.OutOfMemoryException:
                    outcomes.update(
                        {s: {"error": "status_memory_limit"} for s in status_masks}
                    )
                except Stopped:
                    item["error"] = "scope_changed"
                    break
                finally:
                    task.pop("vendor", None)
                    for key in status_history.LIVE_FIELDS:
                        tracker.row.pop(key, None)
            if index in status_batches:
                source = "tencent"
                members = status_batches[index]
                task["vendor"] = source
                try:
                    with cfg.db() as db:
                        allowed = sources.allowed(db, source, ds)
                    if allowed:
                        outcomes.update(_closing_batch(
                            cfg, task, progress, fetcher, call, members, end, False,
                        ))
                    for member in members:
                        result = outcomes.setdefault(member, {})
                        if "received" not in result:
                            attempts = result.get("attempts")
                            result["error"] = attempts[0]["error"] if attempts else "source_disabled"
                except Stopped:
                    item["error"] = "scope_changed"
                    break
                finally:
                    task.pop("vendor", None)
            if ds == "交易状态" and resume_status and not restoring and not revision:
                if index >= status_until:
                    status_until = closing.block_end(parts, index, len(parts))
                    members = [p[3] for p in parts[index:status_until]]
                    status_missing.clear()
                    preferred = candidates(plan["source"], ds, market)
                    try:
                        with cfg.db() as db:
                            guard(db, task, progress)
                            status_done = closing.covered_status(
                                db, members, preferred[0], start, end, initialize, missing=status_missing,
                            ) if preferred else set()
                    except Stopped:
                        item["error"] = "scope_changed"
                        break
                    if index in batches:
                        # 只在首只尚未完成的证券处发送一次批量请求。
                        pending = [s for s in batches.pop(index) if s not in status_done]
                        if len(pending) > 1:
                            batches[index + members.index(pending[0])] = pending
                if symbol in status_done:
                    item["skipped"] = "covered"
                    continue
            if bulk and symbol not in outcomes:
                # 原有东财批次仅补缺，其他交易所也使用同一份 Tushare 截面。
                stop = history_until if windowed else closing.block_end(parts, index, len(parts))
                members = [parts[i][3] for i in range(index, stop) if i not in carried
                           and (not windowed or parts[i][3] in cutoff_only)]
                source = task["vendor"] = tushare.PROVIDER
                try:
                    outcomes = _preferred_close(
                        cfg, task, progress, fetcher, call, members, end, recurring, snapshots,
                    )
                except Stopped:
                    item["error"] = "scope_changed"
                    break
                finally:
                    task.pop("vendor", None)
                missing = [s for s in members if s not in task["close_skips"]
                           and set(outcomes[s]) == {"attempts"}]
                if index in batches:
                    if len(missing) >= 2:
                        batches[index] = missing
                    else:
                        batches.pop(index)
            if not revision and index in batches and (ds, market) not in offline_batches:
                source = closing.PROVIDERS[ds]
                with cfg.db() as db:
                    allowed = sources.allowed(db, source, ds)
                if allowed:
                    task["vendor"] = source
                    try:
                        secondary = _closing_batch(
                            cfg, task, progress, fetcher, call, batches[index], end, recurring,
                        )
                        for member, result in secondary.items():
                            if bulk:
                                result["attempts"] = outcomes[member]["attempts"] + result.get("attempts", [])
                            outcomes[member] = result
                        # 整批网络失败后，本轮同市场同数据集不再反复等待批量入口超时。
                        if any(
                            r.get("attempts") and r["attempts"][-1]["error"] == "network_error"
                            and "error" not in r for r in secondary.values()
                        ):
                            offline_batches.add((ds, market))
                    except Stopped:
                        item["error"] = "scope_changed"
                        break
                    finally:
                        task.pop("vendor", None)
            # 逐股授权仍按当前项复核，避免使用一个自选成员的授权提交其他成员。
            supplement = (
                not mode and prefer and ds in multis and not single and not windowed and not bulk
                and not initialize and not repair and not batch_repairs
                and not task["payload"].get("fill")
            )
            cutoff_stored = False
            if supplement:
                source = task["vendor"] = tushare.PROVIDER
                try:
                    outcome = _preferred_close(
                        cfg, task, progress, fetcher, call, [symbol], end, False, snapshots,
                    )[symbol]
                except Stopped:
                    item["error"] = "scope_changed"
                    break
                finally:
                    task.pop("vendor", None)
                item.update(outcome)
                if "error" in outcome:
                    continue
                cutoff_stored = bool(outcome.get("received"))
            if metric_ranges is None and (not windowed or symbol in cutoff_only) and (reason := task["close_skips"].get(symbol)):
                outcomes.pop(symbol, None)
                item["skipped"] = reason
                continue
            if symbol in outcomes:
                outcome = outcomes.pop(symbol)
                item.update(outcome)
                if "received" in outcome or "skipped" in outcome or "error" in outcome:
                    continue
            if not planned and symbol and ds == "日线" and not repair and plan["source"] != "csv":
                with cfg.db() as db:
                    shared = (
                        bool(mode)
                        or single
                        or wide
                        or bool(
                            task["payload"].get("fill")
                            or task["payload"].get("resolved")
                        )
                        or db.execute(
                            "SELECT 1 FROM shared_dataset WHERE symbol=%s AND dataset='日线'",
                            (symbol,),
                        ).fetchone()
                    )
                    if ds_windows := task["payload"].get("windows", {}).get(symbol):
                        task["daily_ranges"] = [
                            interval
                            for a, b in ds_windows
                            for interval in universe.scheduled_gaps(
                                db,
                                ds,
                                symbol,
                                date.fromisoformat(a),
                                min(gap_end, date.fromisoformat(b)),
                                single=True,
                            )
                        ]
                    elif (mode == "history" and wide and windowed
                          and market in task.get("status_calendars", {})):
                        task["daily_ranges"] = universe.scheduled_gaps(
                            db, ds, symbol, gap_start, gap_end,
                            calendar=task["status_calendars"][market], tracked=True,
                        )
                    elif shared:
                        task["daily_ranges"] = (
                            universe.scheduled_gaps(
                                db,
                                ds,
                                symbol,
                                gap_start,
                                gap_end,
                                single=not wide,
                                force=force, incremental=mode == "incremental", revision=revision, tracked=True,
                            )
                            if mode or recurring
                            or single
                            or (
                                not wide
                                and (
                                    task["payload"].get("fill")
                                    or task["payload"].get("resolved")
                                )
                            )
                            else universe.missing(
                                db,
                                symbol,
                                date.fromisoformat(task["payload"]["daily_end"]),
                                plan["years"],
                                initialize if wide else True,
                                task.get("status_calendars", {}).get(market),
                            )
                        )
                    if shared and not task["daily_ranges"]:
                        item["skipped"] = "covered"
                        try:
                            guard(db, task, progress)
                        except Stopped:
                            item["error"] = "scope_changed"
                            break
                        continue
            if repair:
                # 排队期间可能已被其他任务补齐，或日历、停牌及挂牌资料已有修订。
                day = date.fromisoformat(repair["day"])
                item["repair_day"] = repair["day"]
                try:
                    with cfg.db() as db:
                        guard(db, task, progress)
                        scope = query.browse_scope(db, ds, repair["symbol"], day, day, 1, wide)
                        if batch_repairs and (not scope or symbol not in scope["symbols"]):
                            raise Stopped
                        gaps = coverage.daily_gaps(db, scope) if scope else None
                        if not gaps or day not in gaps["missing"]:
                            item["skipped"] = "gap_unavailable"
                            continue
                except Stopped:
                    item["error"] = "scope_changed"
                    break
            if (ds in events.STOCK_FILTERS or ds == "公司行动") and symbol:
                item["symbol"] = f"{symbol} · {ds}"
            if ds == "技术指标" and plan["source"] != "csv":
                # 派生项排在日线之后，任务完成前提交该股指标，不必等待全市场轮询。
                # 显式强刷重放，普通同步沿用递推状态。
                from ..scoring.config import Rules
                from ..scoring.store import calculate, version_row

                try:
                    with cfg.db() as db:
                        guard(db, task, progress)
                        custom_pool = plan.get("rules", {}).get(ds, {}).get(
                            "scope", "inherit"
                        ) not in ("watch", "inherit")
                        if not symbol or (
                            not custom_pool
                            and not db.execute(
                                "SELECT 1 FROM watchlist_item WHERE symbol=%s FOR SHARE",
                                (symbol,),
                            ).fetchone()
                        ):
                            raise Stopped
                        active = version_row(db)
                        outcome = calculate(
                            db,
                            active["version"],
                            Rules.model_validate(active["config"]),
                            date.fromisoformat(task["payload"].get("daily_end") or str(end)),
                            [symbol],
                            rebuild=force or task["payload"].get("rebuild_technical", False),
                            technical_counts=item,
                            authorized=set(symbols) if custom_pool else None,
                        )
                        guard(db, task, progress)
                    if outcome.get("busy"):
                        item["error"] = "score_busy"
                    elif outcome["errors"]:
                        item["error"] = "invalid_bar"
                    elif not outcome["days"]:
                        item["skipped"] = "no_new_bars"
                except Stopped:
                    item["error"] = "scope_changed"
                    break
                continue
            choices = candidates(plan["source"], ds, market)
            if ds == "日线" and "daily_end" not in task["payload"]:
                choices = [v for v in choices if v != "tencent"]
            if not choices:
                item["error"] = "unsupported_source"
                continue
            adaptive_daily = (
                wide and (initialize or windowed) and ds == "日线"
                and plan["source"] == "auto"
            )
            if adaptive_daily:
                primary = choices[0]
                choices = backoff.daily_order(market, choices)
            if prefer and not bulk and not supplement:
                choices = [tushare.PROVIDER, *choices]
            stopped = False
            status_history_only = False
            for source in choices:
                if source == "tencent" and status_history_only:
                    # 当日快照不能填补过去的交易状态，也不能掩盖历史段失败。
                    continue
                if planned and len({a["provider"] for a in item["attempts"]
                                    if a.get("error")=="no_data"}) >= 2:
                    # 多个来源均返回空时保留缺口，不再用相同窗口轮询所有候选。
                    item["error"]="no_data"
                    break
                if (source, ds) in backoff.rejected:
                    item["attempts"].append({"provider": source, "error": "source_rejected"})
                    item["error"] = "source_rejected"
                    break
                if source == choices[-1]:
                    try:
                        backoff.wait_once(source, ds, heartbeat)
                    except Stopped:
                        return
                if backoff.blocked(source, ds):
                    item["attempts"].append({"provider": source, "error": "circuit_open"})
                    item["error"] = "circuit_open"
                    continue
                with cfg.db() as db:
                    if not sources.allowed(db, source, ds):
                        item["attempts"].append({"provider": source, "error": "source_disabled"})
                        item["error"] = "source_disabled"
                        continue
                task["vendor"] = source
                if source == "tencent" and ds == "日线":
                    before_page = item["received"]
                    try:
                        sync.collect(
                            cfg,
                            task,
                            client,
                            symbol,
                            item,
                            partial(guard, task=task, progress=progress),
                            partial(gate, cfg, task, progress, source),
                        )
                        backoff.record(source, ds, None)
                        # 备用入口成功后只在尝试明细中保留主来源的失败。
                        item.pop("error", None)
                    except Stopped:
                        item["error"] = "scope_changed"
                        stopped = True
                    except SourceError as exc:
                        item["error"] = str(exc)
                        backoff.record(source, ds, str(exc))
                        if (
                            str(exc)
                            in {
                                "rate_limited",
                                "network_error",
                                "no_data",
                                "invalid_response",
                            }
                            and item["received"] == before_page
                        ):
                            continue
                    break
                # 非腾讯日线同样遵守收盘截止时间，避免盘中数据覆盖完整日线。
                window_end = date.fromisoformat(task["payload"]["daily_end"]) if (
                    (ds in DERIVED or ds in ("日线", "指数")) and source != "csv" and "daily_end" in task["payload"]
                ) else end
                if cutoff_stored:
                    # 已有授权截面时，历史来源不能覆盖刚写入的当日事实。
                    window_end -= timedelta(days=1)
                # 估算比值不能推进正式因子的水位，否则主源恢复后会跳过缺口。
                cursor_dataset = (
                    "复权因子:back_close_ratio"
                    if ds == "复权因子" and source == "eastmoney"
                    else ds
                )
                if ds == "复权因子" and source == "tushare_pro":
                    cursor_dataset = "复权因子:tushare_adj_factor"
                # 旧交易状态水位混有腾讯快照，不能证明已请求历史区间。
                if ds == "交易状态" and source == "baostock":
                    cursor_dataset = "交易状态:baostock"
                latest_only = wide and not initialize and not recurring and ds in ("股本", "指标")
                if latest_only:
                    # 仅保存最新一期的检查不能证明历史报告期已覆盖。
                    cursor_dataset = f"{ds}:latest:{source}"
                attempt = {"provider": source, "error": None}
                item["attempts"].append(attempt)
                try:
                    if source in licensed.NAMES and source not in auth:
                        with cfg.db() as db:
                            auth[source] = {"provider": source, "token": licensed.credential(db, cfg, source)}
                    if source == "tushare_pro" and ds == "指数":
                        _tushare_indices(cfg, task, progress, call, market, start, window_end, item, auth[source])
                        backoff.record(source, ds, None)
                        item.pop("error", None)
                        break
                    if ds in ("历史成分", "六类池") and source != "csv":
                        day = date.fromisoformat(snapshot["day"]) if snapshot else end
                        _collect_snapshot(cfg, task, progress, call, day, item, ds, source)
                        break
                    if ds in events.REPORTS and source == "eastmoney":
                        _collect_events(
                            cfg, task, progress, call, ds, event_markets.get(ds, [market]),
                            start, end, item, symbol
                        )
                        item.pop("error", None)
                        break
                    with cfg.db() as db:
                        guard(db, task, progress)
                        calendar_window = (
                            ((start, window_end) if force else calendars.missing_window(db, market, source, start, window_end))
                            if ds == "日历" and source != "csv" else None
                        )
                        missing = {}
                        tracked = (symbols and all(stock_tracking.STOCK.fullmatch(s) for s in symbols)
                                   and ds not in ("指数", "指数估值") and source not in ("local", "csv")
                                   and not force and not repair)
                        if tracked:
                            cursors = stock_tracking.bounds(db, ds, symbols)
                        elif force or source in ("local", "csv"):
                            cursors = {}
                        else:
                            cursors = _read_cursors(db, cursor_dataset, market, symbols)
                        if (not tracked and mode == "history" and cursors and start <= window_end
                                and strategy_of(ds) in ("watermark_7d", "watermark_3d", "period_upsert")
                                and ds not in ("日线", "估值", "交易状态", "资金分档")):
                            missing = modes.missing(db, cursor_dataset, market, symbols, start, window_end)
                            # 日期覆盖不代表当天分时已收齐。补历史空洞时也要取当天新增记录。
                            if ds in ("分钟", "逐笔成交"):
                                for intervals in missing.values():
                                    if not intervals or intervals[-1][1] < window_end:
                                        intervals.append((window_end, window_end))
                        gaps = None
                        if source == "local" and ds == "筹码分布" and not force:
                            gaps = indicators.chip_ranges(db, symbol, start, window_end)
                        if initialize and ds == "交易状态" and source == "baostock":
                            gaps = status_missing.get(symbol)
                        if metric_ranges is not None:
                            gaps = metric_ranges
                        elif (mode and symbol or recurring or single or (wide and task["payload"].get("fill"))) and (ds in ("估值", "资金分档") or (
                            ds == "交易状态" and source == "baostock"
                        )):
                            gaps = universe.scheduled_gaps(
                                db, ds, symbol, gap_start, gap_end, single=not wide, force=force,
                                incremental=mode == "incremental", revision=revision, tracked=True,
                            )
                            if ds == "交易状态" and gaps and gaps[-1][1] < gap_end:
                                status_history_only = True
                        if not mode and (recurring or single or (wide and task["payload"].get("fill"))) and ds in (
                            "复权因子", "股本", "指标", "财报头", "财报原项", "预告快报", "分部经营", *STATEMENTS,
                        ):
                            limit = gap_end if single and ds in ("复权因子", "股本", "指标") else end
                            gaps = universe.sparse_ranges(
                                db, ds, symbol, start_date(limit, plan["years"]), limit,
                                cursors.get(symbol, (None, None)),
                            )
                        last_observed = None
                        if (not mode and strategy_of(ds) == "period_upsert" and symbol and symbol in cursors
                                and gaps is None and not latest_only):
                            last_observed = db.execute(
                                f'SELECT max(business_date) AS day FROM "{table_name(ds)}" '
                                'WHERE symbol=%s AND business_date BETWEEN %s AND %s',
                                (symbol, start, window_end),
                            ).fetchone()["day"]
                        cache["observed"] = {}
                        cache["public_starts"] = {}
                        cache["requested"] = {}
                        cache.pop("ths_years", None)
                        if (
                            index in ths_names
                            and ds in feeds.public.RANGED
                            and ths_names[index] in checks.years
                            and not force
                            and not revision
                        ):
                            cache["ths_years"] = checks.years[ths_names[index]]
                        if ds in DATASETS and source == "akshare" and not force:
                            cache["observed"] = feeds.public.observed_days(
                                db, ds, market, symbols, start, window_end, cache["targets"]
                            )
                            if ds in feeds.public.RANGED and cache["observed"]:
                                cache["requested"] = {
                                    r["symbol"]: r["requested_from"] for r in db.execute(
                                        """SELECT symbol, requested_from FROM sync_cursor
                                           WHERE dataset=%s AND market=%s AND symbol=ANY(%s)""",
                                        (ds, market, list(cache["observed"])),
                                    )
                                }
                        # 仅复用排队之后完成且覆盖本次区间的请求，不能按日期跳过盘中刷新。
                        if (
                            not force and ds == "分钟" and source == "sina" and task.get("created")
                            and db.execute(
                                """SELECT 1 FROM sync_cursor WHERE dataset='分钟' AND market=%s
                                   AND symbol=%s AND earliest_date<=%s AND latest_date>=%s
                                   AND last_synced_at>=%s""",
                                (market, symbol, start, window_end, task["created"]),
                            ).fetchone()
                        ):
                            gaps = []

                    # 按水位线为每只股/市场分组计算增量日期区间
                    window_groups: dict[tuple[date, date], list[str]] = {}
                    cache["latest_only"] = latest_only
                    cache["period_window"] = not latest_only and ds in ("股本", "指标")
                    if "daily_ranges" in task:
                        window_groups = {
                            interval: symbols
                            for interval in universe.daily_pages(task["daily_ranges"], source)
                        }
                    elif gaps is not None:
                        window_groups = {interval: symbols for interval in gaps}
                    elif repair:
                        day = date.fromisoformat(repair["day"])
                        window_groups[(day, day)] = symbols
                    elif source in ("local", "csv"):
                        window_groups[(start, end)] = symbols
                    elif index in ths_names:
                        if cache.get("ths_years", True):
                            window_groups[(start, window_end)] = []
                    elif latest_only:
                        # 生效日和报告期通常早于采集日。日常更新只接收最近一条，
                        # 避免把历史全量带入日常任务。
                        window_groups[(start_date(end, plan["years"]), end)] = symbols
                    elif ds == "日历":
                        if calendar_window:
                            window_groups[calendar_window] = []
                    elif (source in ("tencent", "sina") and ds == "行情快照") or (source == "tencent" and ds == "交易状态"):
                        # 休市时返回最近交易日的快照，按真实报价日期去重。
                        window_groups[(end - timedelta(days=7), end)] = symbols
                    elif mode in ("history", "incremental") and strategy_of(ds) in (
                        "watermark_7d", "watermark_3d", "period_upsert",
                    ):
                        for sym in symbols or [""]:
                            bounds = cursors.get(sym, (None, None))
                            intervals = missing.get(sym, modes.windows(mode, start, window_end, *bounds, revision))
                            for interval in intervals:
                                group = window_groups.setdefault(interval, [])
                                if sym:
                                    group.append(sym)
                    elif not symbols:
                        earliest, latest = cursors.get("", (None, None))
                        for lo, hi in incremental_ranges(ds, start, window_end, earliest, latest):
                            window_groups[(lo, hi)] = []
                    else:
                        for sym in symbols:
                            earliest, latest = cursors.get(sym, (None, None))
                            if (
                                wide and ds not in ("股本", "指标", "估值", "资金分档", "交易状态")
                                and earliest
                                and earliest <= start
                                and latest
                                and latest >= window_end
                            ):
                                continue
                            for lo, hi in incremental_ranges(
                                ds, start, window_end, earliest, latest, last_observed=last_observed,
                            ):
                                window_groups.setdefault((lo, hi), []).append(sym)

                    if cutoff_stored:
                        window_groups = {
                            (lo, min(hi, window_end)): group
                            for (lo, hi), group in window_groups.items() if lo <= window_end
                        }
                    if not window_groups:
                        if not item["received"]:
                            item["skipped"] = "covered"
                        item.pop("error", None)
                        break

                    dividends = ds == "公司行动" and source == "baostock"
                    if dividends:
                        # SDK 只支持整年查询。各年度各走一次出站授权，读完后逐股提交。
                        window_groups = {
                            (max(lo, date(year, 1, 1)), min(hi, date(year, 12, 31))): members
                            for (lo, hi), members in window_groups.items()
                            for year in range(lo.year, hi.year + 1)
                        }
                    batch_by_key: dict[str, dict] = {}
                    completed_windows = []
                    # 每个窗口独立确认。任意窗口缺乏明确证据时保留原有 no_data。
                    cache.pop("covered", None)
                    all_empty = True
                    for (win_start, win_end), win_symbols in window_groups.items():
                        cache.pop("confirmed_empty", None)
                        window = fetcher.transform_query(source, ds, market, win_symbols, win_start, win_end)
                        tracker.request(source, {"symbol": ",".join(win_symbols), "start_date": win_start, "end_date": win_end})
                        if source == "local":
                            with cfg.db() as db:
                                guard(db, task, progress)
                                incoming = indicators.derive(db, window)
                        else:
                            incoming = fetcher.extract_data(
                                window, call, cfg.inbox, auth[source] if source in licensed.NAMES else cache
                            )
                        seen_days: set[tuple[str, str]] = set()
                        received_in_window = False
                        for n, row in enumerate(incoming):
                            if n and n % 2000 == 0:
                                with cfg.db() as db:
                                    guard(db, task, progress)
                            fact = fetcher.transform_data(window, row)
                            if fact is None:
                                continue
                            key, business, sid, body = fact.key, fact.business, fact.symbol, fact.body
                            # 与腾讯整页校验一致，避免按响应顺序任取一条冲突行情。
                            if ds == "日线" and source != "csv":
                                if (sid, business) in seen_days:
                                    raise ValueError("invalid_bar")
                                seen_days.add((sid, business))
                            if len(batch_by_key) >= 100000 and key not in batch_by_key:
                                raise ValueError("invalid_batch")
                            received_in_window = True
                            if ds == "行情快照" and key in batch_by_key:
                                previous = batch_by_key[key]["b"]["quote_at"]
                                if datetime.fromisoformat(previous) > datetime.fromisoformat(body["quote_at"]):
                                    continue
                            batch_by_key[key] = {
                                "k": key,
                                "d": business,
                                "s": sid,
                                "b": body,
                            }
                        all_empty &= cache.pop("confirmed_empty", False)
                        # 上市前的扩展窗口可能为空，不能因此丢弃有效尾段或推进空段水位。
                        # 公开源返回的行只证明对应业务日，不以请求起止日期推断历史已齐。
                        if ds in DATASETS:
                            continue
                        if received_in_window or dividends:
                            completed_windows.append((win_start, win_end, win_symbols))
                    batch = list(batch_by_key.values())
                    if latest_only and batch:
                        latest_day = max(r["d"] for r in batch)
                        batch = [r for r in batch if r["d"] == latest_day]
                    if ds == "行情快照" and source in ("tencent", "sina"):
                        # 只记录响应中实收的证券与业务日，不把回看区间当成历史覆盖。
                        observed_days: dict[date, list[str]] = {}
                        for record in batch:
                            observed_days.setdefault(
                                date.fromisoformat(record["d"]), []
                            ).append(record["s"])
                        completed_windows = [
                            (day, day, codes) for day, codes in observed_days.items()
                        ]
                        missing = sorted(set(symbols) - {r["s"] for r in batch})
                        if missing:
                            item["failed"] = missing
                    if not batch and not dividends:
                        if all_empty:
                            if tracked and not latest_only:
                                with cfg.db() as db:
                                    guard(db, task, progress)
                                    for (lo, hi), group in window_groups.items():
                                        stock_tracking.record(db, ds, source, (), checked={s:(lo,hi) for s in group})
                            item.pop("error", None)
                            item["skipped"] = "covered" if cache.pop("covered", False) else "confirmed_empty"
                            backoff.record(source, ds, None)
                            break
                        raise ValueError("no_data")
                except Stopped:
                    stopped = True
                    item["error"] = "scope_changed"
                    break
                except Exception as exc:  # noqa: BLE001 -- 隔离适配器失败，绝不记录外部正文
                    attempt["error"] = item["error"] = _adapter_error(exc)
                    backoff.record(source, ds, item["error"])
                    if isinstance(exc, tushare.Limited):
                        with cfg.db() as db:
                            cooldown(db, tushare.pace_key(source, ds, market), exc.seconds)
                    if source == tushare.PROVIDER and prefer:
                        if item["error"] == "rate_limited":
                            # 长任务在冷却结束后仍可恢复主源；实际出站再核对共享时隙。
                            delay = exc.seconds if isinstance(exc, tushare.Limited) else 60
                            ts_unavailable[api] = time.monotonic() + delay
                        elif item["error"] in {"source_rejected", "credential_missing", "credential_invalid"}:
                            ts_unavailable[api] = float("inf")
                        if item["error"] != "identity":
                            continue
                    if source == "tushare_pro" and item["error"] == "source_rejected":
                        backoff.rejected.add((source, ds))
                    if (source, ds, item["error"]) == ("akshare", "个股投票", "source_rejected"):
                        backoff.rejected.add((source, ds))
                    if source == "akshare" and item["error"] == "rate_limited":
                        with cfg.db() as db:
                            cooldown(db, source, retry_seconds(None))
                    if item["error"] in {"identity", "source_rejected"} or (
                        isinstance(exc, httpx.HTTPStatusError)
                        and exc.response.status_code in (401, 403)
                    ):
                        break
                    continue
                tracker.writing = True
                try:
                    with cfg.db() as db:
                        guard(db, task, progress)
                        written = (
                            store_daily(db, task, market, source, batch)
                            if ds == "日线"
                            else store(db, task, ds, market, source, batch)
                        )
                        if (
                            (source not in ("local", "csv") or (source == "local" and ds == "筹码分布"))
                            and not repair
                        ):
                            for win_start, win_end, win_symbols in completed_windows:
                                if tracked and ds != "日线" and not latest_only:
                                    actual = {r["s"] for r in batch if str(win_start) <= str(r["d"]) <= str(win_end)}
                                    stock_tracking.record(db, ds, source, (), checked={
                                        s: (win_start, win_end) for s in win_symbols if s in actual
                                    })
                                _advance_cursors(
                                    db, cursor_dataset, market, win_symbols, end if latest_only else win_start, win_end
                                )
                        if index in ths_names and ds in feeds.public.RANGED and batch:
                            preflight.record_prefix(
                                db,
                                ds,
                                market,
                                ths_names[index],
                                start,
                                batch,
                                cache.get("ths_years"),
                            )
                        if cache["public_starts"]:
                            feeds.public.record_starts(db, ds, market, cache["public_starts"])
                        guard(db, task, progress)
                except Stopped:
                    stopped = True
                    item["error"] = "scope_changed"
                    break
                finally:
                    tracker.writing = False
                backoff.record(source, ds, None)
                tracker.log("更新成功", source, received=len(batch), written=written)
                attempt["received"] = len(batch)
                item["received"] += len(batch)
                item["written"] += written
                if prefer and source == tushare.PROVIDER and ds == "日线" and not repair:
                    # 仅补主源未返回且本地日历确认开市的缺口，保留已提交记录。
                    with cfg.db() as db:
                        remaining = universe.daily_holes(
                            db, symbol, window_groups, batch,
                        )
                    if remaining:
                        task["daily_ranges"] = remaining
                        attempt["error"] = item["error"] = "incomplete"
                        continue
                if ds == "行情快照" and item.get("failed"):
                    item["error"] = "incomplete"
                else:
                    item.pop("error", None)
                break
            if stopped:
                break
            if planned and not item.get("error"):
                with cfg.db() as db:
                    daily_history.verify_fill(db, symbol, needs[symbol], daily_first, daily_last, item)
            if adaptive_daily and source != tushare.PROVIDER and item["received"] and not item.get("error"):
                if source == primary:
                    backoff.daily_backup.pop(market, None)
                else:
                    backoff.daily_backup[market] = source
            if ds == "行情快照" and item.get("error") and not item.get("received"):
                item["failed"] = symbols
    tracker.finish()
    failures = sum("error" in r for r in results)
    state = (
        "succeeded"
        if not failures
        else "failed"
        if failures == len(results) and not any(r["written"] for r in results)
        else "partial"
    )
    with cfg.db() as db:
        if sync.heartbeat(db, task, 100):
            db.execute(
                "UPDATE job SET state=%s,result=%s,finished_at=now(),lease_until=NULL WHERE id=%s",
                (state, Jsonb(results), task["id"]),
            )
            audit(db, "collection_" + state)

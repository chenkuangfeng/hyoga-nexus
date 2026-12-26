"""按有效授权合并兼容窗口，差集派发沿用采集队列、限速和租约。"""

import hashlib
import shutil
from collections import defaultdict
from datetime import date, datetime, timedelta

from psycopg import Connection
from psycopg.types.json import Jsonb

from ..collection.catalog import candidates
from ..collection.tables import strategy_of
from ..config import Settings
from ..market.windows import ZONE, cutoff
from .events import active_hits
from .models import Demand, Options, Template

DAY = timedelta(days=1)


def control(db, *, lock=False):
    """任务提交与配置写入共用单行锁，避免超额预留。"""
    return db.execute(
        "SELECT * FROM research_control" + (" FOR UPDATE" if lock else "")
    ).fetchone()


def changed(db):
    """授权版本变化后取消未领取的旧分片；运行分片由 guard 拦截。"""
    db.execute(
        "UPDATE research_control SET version=version+1,next_check=NULL,blocked=NULL"
    )
    db.execute("""INSERT INTO research_policy(version,options)
                   SELECT version,options FROM research_control""")
    db.execute("""UPDATE job SET state='cancelled',finished_at=now(),error='scope_changed'
               WHERE payload ? 'research' AND state='queued'""")


def members(db, group, today):
    """按生效日取当前组成员，观测快照不能跨日期外推。"""
    return [
        r["symbol"]
        for r in db.execute(
            """SELECT symbol FROM (
        SELECT DISTINCT ON(symbol) symbol, valid_to, extra, valid_from
        FROM board_member_history WHERE group_id=%s AND valid_from<=%s
        ORDER BY symbol,valid_from DESC,id DESC) m
        WHERE (valid_to IS NULL OR valid_to>%s) AND (extra->>'observation_only' IS DISTINCT FROM 'true' OR valid_from=%s)""",
            (group, today, today, today),
        )
    ]


def merge(intervals):
    """只合并重叠或相邻的闭区间，不跨越未授权日期。"""
    result = []
    for start, end in sorted(intervals):
        if result and start <= result[-1][1] + DAY:
            result[-1] = (result[-1][0], max(end, result[-1][1]))
        else:
            result.append((start, end))
    return result


def needs(db, options, now, *, automatic=False, update=False, preview=None):
    """按来源、标的、数据集归并窗口，保留原始需求用于撤回和延期。"""
    today = now.date()
    entries = db.execute("""SELECT * FROM research_demand WHERE revoked_at IS NULL
                         AND (expires_at IS NULL OR expires_at>clock_timestamp()) ORDER BY id""").fetchall()
    hits = active_hits(db, options, today, update=update)
    intervals = defaultdict(list)
    issues = []

    def add(symbol, template, start=None, end=None):
        if automatic and not template.automatic:
            return
        for ds, days in template.windows.items():
            hi = min(end or today, cutoff(now) if ds == "日线" else today)
            lo = start or hi - (days - 1) * DAY
            if hi < lo:
                continue
            if strategy_of(ds) == "daily_latest":
                if hi < today:
                    issues.append([symbol, ds, "no_historical_snapshot"])
                    continue
                lo = today
            sources = candidates(template.source, ds, symbol[:2])
            if not set(sources) - set(options.disabled):
                issues.append(
                    [symbol, ds, "disabled" if sources else "unsupported_source"]
                )
                continue
            intervals[symbol, ds, template.source].append((lo, hi))

    for spec in (
        [preview] if preview else [Demand.model_validate(r["spec"]) for r in entries]
    ):
        template = spec.template or getattr(options, spec.tier)
        targets = spec.symbols or members(db, spec.group, today)
        if not targets:
            issues.append([spec.group, "历史成分", "no_members"])
        for symbol in targets:
            add(symbol, template, spec.start, spec.end)
    if not preview:
        for hit in hits:
            if hit["status"] == "active":
                if hit["start"]:
                    add(
                        hit["symbol"],
                        Template.model_validate(hit["settings"]["template"]),
                        hit["start"],
                    )
                else:
                    issues.append([hit["symbol"], "日历", "insufficient_history"])
    return (
        {key: merge(values) for key, values in intervals.items()},
        entries,
        hits,
        issues,
    )


def gaps(db, key, lo, hi):
    """按实际日线和本计划已成功请求的窗口进行差集。未知日历不视作休市。"""
    symbol, ds, source = key
    spans = []
    if ds == "日线":
        # 仅自动择源可复用其他来源的同口径日线。
        rows = db.execute(
            """SELECT day FROM daily_bar WHERE symbol=%s AND day BETWEEN %s AND %s
            AND adjust='none' AND currency=%s AND (%s='auto' OR provider=%s)
            UNION SELECT calendar_date FROM trade_calendar WHERE market=%s AND is_open=false
            AND calendar_date BETWEEN %s AND %s
            UNION SELECT business_date FROM security_status WHERE symbol=%s AND suspended
            AND business_date BETWEEN %s AND %s ORDER BY day""",
            (
                symbol,
                lo,
                hi,
                "HKD" if symbol.startswith("HK.") else "CNY",
                source,
                source,
                symbol[:2],
                lo,
                hi,
                symbol,
                lo,
                hi,
            ),
        )
        spans = [(r["day"], r["day"]) for r in rows]
    else:
        spans = [
            (max(lo, r["lo"]), min(hi, r["hi"]))
            for r in db.execute(
                """
            SELECT lo,hi FROM research_cache WHERE target=%s
            AND hi>=%s AND lo<=%s AND expires_at>clock_timestamp()""",
                ("|".join(key), lo, hi),
            )
        ]
    for a, b in merge(spans):
        if lo < a:
            yield lo, a - DAY
        lo = b + DAY
    if lo <= hi:
        yield lo, hi


def capacity(db, cfg, *, already_reserved=False):
    """数据库已用量和本地卷余量均扣减在途预留，返回保守可用字节。"""
    data = db.execute("""SELECT pg_database_size(current_database()) AS used,
        coalesce(sum((payload->'research'->>'bytes')::bigint),0)::bigint AS reserved
        FROM job WHERE state IN ('queued','running') AND payload ? 'research'""").fetchone()
    try:
        free = shutil.disk_usage(cfg.research_volume).free
    except OSError:
        # 挂载卷不可用时保留查询能力，禁止派发和已预留任务出站。
        free = 0
    available = (
        int(
            min(
                cfg.research_budget_gb * 10**9 - data["used"],
                free - cfg.research_reserve_gb * 10**9,
            )
        )
        - data["reserved"]
    )
    return dict(
        data,
        free=free,
        available=max(0, available),
        # 余额恰为零时，已纳入预留的分片仍可执行。
        blocked=free == 0 or available < 0 or (available == 0 and not already_reserved),
        budget=int(cfg.research_budget_gb * 10**9),
        floor=int(cfg.research_reserve_gb * 10**9),
    )


def plan(db: Connection, cfg: Settings, *, submit=False, automatic=False, preview=None):
    """预估不产生订阅或任务；派发时复核额度与在途重复，单次最多创建 100 个分片。"""
    state = control(db, lock=submit)
    options = Options.model_validate(state["options"])
    now = datetime.now(ZONE)
    windows, entries, hits, issues = needs(
        db, options, now, automatic=automatic, update=submit, preview=preview
    )
    quota = capacity(db, cfg)
    pending = defaultdict(list)
    for r in db.execute("""SELECT payload FROM job WHERE payload ? 'research'
                           AND state IN ('queued','running')"""):
        p = r["payload"]
        pending[p["research"]["key"]].append(
            (date.fromisoformat(p["start"]), date.fromisoformat(p["end"]))
        )
    items = []
    queued = []
    remaining = quota["available"]
    for key, ranges in sorted(windows.items()):
        symbol, ds, source = key
        token = "|".join(key)
        for a, b in ranges:
            for lo, hi in gaps(db, key, a, b):
                while lo <= hi:
                    end = min(hi, lo + timedelta(days=599 if ds == "日线" else 365))
                    size = ((end - lo).days + 1) * (
                        262144 if ds in ("分钟", "逐笔成交") else 4096
                    )
                    reason = None
                    if any(x <= end and y >= lo for x, y in pending[token]):
                        reason = "pending"
                    elif size > remaining:
                        reason = "capacity"
                    elif len(queued) >= 100:
                        reason = "batch_limit"
                    item = {
                        "symbol": symbol,
                        "dataset": ds,
                        "source": source,
                        "start": lo,
                        "end": end,
                        "bytes": size,
                        "blocked": reason,
                    }
                    items.append(item)
                    if not reason:
                        remaining -= size
                    if submit and not reason:
                        payload = {
                            "start": str(lo),
                            "end": str(end),
                            "daily_end": str(end),
                            "rate": 60,
                            "research": {
                                "version": state["version"],
                                "key": token,
                                "bytes": size,
                                "automatic": automatic,
                            },
                            "selection": {
                                "symbols": [symbol],
                                "source": source,
                                "markets": [symbol[:2]],
                                "years": 1,
                                "datasets": [ds],
                                "retries": 1,
                                "retry_delay": 2,
                            },
                        }
                        stamp = f"{state['version']}:{token}:{lo}:{end}:{now.date()}"
                        request = (
                            "research:" + hashlib.sha256(stamp.encode()).hexdigest()
                        )
                        row = db.execute(
                            """INSERT INTO job(kind,request_key,payload,trigger_type)
                            VALUES ('collection',%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
                            (
                                request,
                                Jsonb(payload),
                                "scheduled" if automatic else "manual",
                            ),
                        ).fetchone()
                        if row:
                            queued.append(row["id"])
                        else:
                            item["blocked"] = "already_requested"
                    lo = end + DAY
    if submit:
        db.execute(
            "UPDATE research_control SET blocked=%s",
            ("capacity" if any(i["blocked"] == "capacity" for i in items) else None,),
        )
    return {
        "options": options,
        "version": state["version"],
        "entries": entries,
        "hits": hits,
        "issues": issues,
        "quota": quota,
        "items": items,
        "queued": queued,
        "estimated_bytes": sum(i["bytes"] for i in items),
        "symbols": len({k[0] for k in windows}),
        "requests": len(items),
    }


def authorized(db, payload, cfg):
    """在每次出站及提交时复算授权，失效、缩窗、预算不足均拒绝。"""
    state = db.execute("SELECT * FROM research_control FOR SHARE").fetchone()
    meta = payload["research"]
    if (
        meta["version"] != state["version"]
        or capacity(db, cfg, already_reserved=True)["blocked"]
    ):
        return False
    windows, *_ = needs(
        db,
        Options.model_validate(state["options"]),
        datetime.now(ZONE),
        automatic=meta["automatic"],
    )
    key = tuple(meta["key"].split("|"))
    return any(
        str(a) <= payload["start"] <= payload["end"] <= str(b)
        for a, b in windows.get(key, [])
    )


def tick(db, cfg):
    """后台每小时复核自动订阅和当日事件，临时授权永不自动续采。"""
    if db.execute("""UPDATE research_control SET next_check=now()+interval '1 hour'
             WHERE (next_check IS NULL OR next_check<=now()) AND
             (options<>'{}'::jsonb OR EXISTS(SELECT FROM research_demand WHERE revoked_at IS NULL))
             RETURNING version""").fetchone():
        plan(db, cfg, submit=True, automatic=True)


def allowed(db, source: str) -> bool:
    """事务内锁定来源策略，撤权与事实提交串行化。"""
    return source not in db.execute(
        "SELECT options FROM research_control FOR SHARE"
    ).fetchone()["options"].get("disabled", [])

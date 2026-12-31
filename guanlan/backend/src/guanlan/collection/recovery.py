"""按计划执行结果诊断与恢复。只使用服务器保存的范围，不接受客户端传入证券。"""

from collections import Counter, defaultdict
from datetime import datetime

from ..market.windows import ZONE
from . import pools, tushare
from .catalog import candidates


def diagnose(db, code: str) -> dict | None:
    """统计最近三十次终态执行中的实收时间。覆盖率按本次配置的数据集统计。"""
    schedule = db.execute(
        "SELECT schedule_config FROM schedule_task WHERE code=%s", (code,)
    ).fetchone()
    if not schedule:
        return None
    plan = schedule["schedule_config"].get("collection") or {}
    names = plan.get("datasets", [])
    symbols = [r["symbol"] for r in db.execute("SELECT symbol FROM watchlist_item")]
    if code in ("universe", "quotes"):
        symbols = [
            r["symbol"]
            for r in db.execute(
                "SELECT DISTINCT ON (market) symbol FROM a_share WHERE market=ANY(%s) ORDER BY market,symbol",
                (plan.get("exchanges", []),),
            )
        ]
    providers = defaultdict(set)
    preferred = tushare.enabled(db)
    for name, market, _ in (
        pools.resolve(db, plan, symbols, datetime.now(ZONE).date())[0]
        if names
        else []
    ):
        providers[name].update(
            candidates(
                plan.get("rules", {}).get(name, {}).get("source") or plan["source"],
                name,
                market,
                prefer_tushare=preferred,
            )
        )
    history = db.execute(
        """SELECT id,state,finished_at,error,payload->>'end' AS run_day,coalesce(payload->'authorization',payload->'selection') AS plan,
           payload ?| ARRAY['repair','repairs','snapshot','member_day'] AS targeted
           FROM job WHERE schedule_code=%s AND state NOT IN ('queued','running')
           ORDER BY id DESC LIMIT 30""",
        (code,),
    ).fetchall()
    latest = history[0] if history else {}
    rows = {
        name: {
            "dataset": name,
            "sources": sorted(providers[name]),
            "success": 0,
            "skipped": 0,
            "empty": 0,
            "failed": 0,
            "received": 0,
            "errors": Counter(),
            "last_success": None,
        }
        for name in names
    }
    if history:
        closed = {
            r["market"]
            for r in db.execute(
                "SELECT market FROM trade_calendar WHERE business_date=%s AND is_open=false",
                (latest["run_day"],),
            )
        }
        # 由数据库聚合，避免将数万条逐股明细发送到前端。
        for r in db.execute(
            """SELECT j.id, i->>'dataset' AS name, i->>'error' AS error,i->>'market' AS market,
               count(*) FILTER (WHERE i->>'error' IS NULL AND i ? 'skipped'
                   AND i->>'skipped' <> 'confirmed_empty') AS skipped,
               count(*) FILTER (WHERE i->>'skipped' = 'confirmed_empty') AS confirmed_empty,
               count(*) FILTER (WHERE i->>'error' IS NOT NULL OR NOT i ? 'skipped') AS n,
               sum(coalesce((i->>'received')::bigint,0)) AS received
               FROM job j CROSS JOIN LATERAL jsonb_array_elements(j.result) i
               WHERE j.id=ANY(%s) AND i->>'dataset'=ANY(%s)
               GROUP BY 1,2,3,4 ORDER BY j.id DESC""",
            ([j["id"] for j in history], names),
        ):
            row = rows[r["name"]]
            if r["received"] and not r["error"] and not row["last_success"]:
                row["last_success"] = next(
                    j["finished_at"] for j in history if j["id"] == r["id"]
                )
            if r["id"] != latest["id"]:
                continue
            row["received"] += r["received"]
            row["skipped"] += r["skipped"]
            row["empty"] += r["confirmed_empty"]
            if r["error"]:
                reason = r["error"]
                if (
                    reason == "no_data"
                    and r["market"] in closed
                    and r["name"] in ("行情快照", "盘口快照", "交易状态", "日线")
                ):
                    reason = "closed_day"
                row["errors"][reason] += r["n"]
                row["empty" if r["error"] == "no_data" else "failed"] += r["n"]
            else:
                row["success"] += r["n"]
    for row in rows.values():
        row["status"] = (
            "no_target"
            if not row["sources"]
            else "failed"
            if row["failed"]
            else "empty"
            if row["empty"]
            else "ok"
            if row["received"]
            else "covered"
            if row["skipped"]
            else "pending"
        )
    return {
        "limits": local_limits(db, plan) if "六类池" in names else None,
        "base": latest.get("id"),
        "error": latest.get("error"),
        "retryable": latest.get("plan") == plan
        and not latest.get("targeted")
        and latest.get("state") in ("partial", "failed"),
        "rows": list(rows.values()),
    }


def retry_scope(db, code, base, plan):
    """仅重放最近一次同配置任务中的失败项。历史定点修复仍走原有缺口校验。"""
    job = db.execute(
        """SELECT id,payload,result,state,trigger_type FROM job WHERE schedule_code=%s
           ORDER BY id DESC LIMIT 1""",
        (code,),
    ).fetchone()
    if not job or job["id"] != base or job["state"] not in ("partial", "failed"):
        return None
    payload = job["payload"]
    if plan != payload.get("authorization",payload["selection"]) or any(
        k in payload for k in ("repair", "repairs", "snapshot", "member_day")
    ):
        return None
    phases = defaultdict(dict)
    scope = defaultdict(lambda: defaultdict(set))
    for item in job["result"] or payload.get("retry_targets", []):
        ds = item.get("dataset")
        if not item.get("error") or ds not in plan["datasets"]:
            continue
        market = item.get("market")
        if not market or not item.get("symbol"):
            continue
        key = item["symbol"].split(" · ")[0]
        if code == "universe" and item.get("phase") in ("current", "history"):
            # 同股两轮都失败时两轮均重放，旧日志无阶段标记仍按水位续采。
            prior = phases[ds].setdefault(key, item["phase"])
            if prior != item["phase"]:
                phases[ds][key] = "both"
        if (
            "/" in key
            and market in key.split("/")
            and all(m in ("SH", "SZ", "BJ", "HK") for m in key.split("/"))
        ):
            for m in key.split("/"):
                scope[ds][m].add("*")
            continue
        if ds in payload.get("member_targets", {}):
            values = item.get("members", [])
        elif ds == "行情快照" and plan["source"] != "csv":
            values = item.get("failed") or item.get("requested_symbols", [])
        else:
            values = [key] if key.startswith(market + ".") else ["*"]
        if values:
            scope[ds][market].update(values)
    if not scope:
        return None
    return {
        "base": base,
        "operation": payload.get("operation"),
        "revisions": payload.get("revisions", {}),
        "end": payload["end"],
        "daily_end": payload["daily_end"],
        "fill": payload.get("fill"),
        "phases": dict(phases),
        "initialize": bool(payload.get("initialize")),
        "recurring": code == "universe"
        and (
            job["trigger_type"] == "scheduled" or payload.get("scheduled_resume", False)
            or payload.get("retry", {}).get("recurring", False)
        ),
        "scope": {
            ds: {m: sorted(ss) for m, ss in markets.items()}
            for ds, markets in scope.items()
        },
    }


def restrict(targets, retry):
    """将历史失败范围与当前计划的合法目标取交集，禁止空证券列表退化为市场请求。"""
    if not retry:
        return targets
    selected = []
    for ds, market, symbols in targets:
        values = set(retry["scope"].get(ds, {}).get(market, []))
        if not values:
            continue
        if symbols and "*" not in values:
            symbols = [s for s in symbols if s in values]
            if not symbols:
                continue
        selected.append((ds, market, symbols))
    return selected


def local_limits(db, plan):
    """按当前可见范围统计最近开市日的收盘触板数，缺少确切限价时不推算。"""
    from datetime import datetime

    from ..market.windows import ZONE, cutoff
    from .query import browse_scope

    markets = set(plan.get("markets") or ["SH", "SZ", "BJ"]) & {"SH", "SZ", "BJ"}
    day = db.execute(
        """SELECT max(business_date) d FROM trade_calendar
        WHERE market=ANY(%s) AND is_open AND business_date<=%s""",
        (sorted(markets), cutoff(datetime.now(ZONE))),
    ).fetchone()["d"]
    if not day:
        return {"day": None}

    def visible(name):
        symbols = set()
        for wide in (True, False):
            scope = browse_scope(db, name, "", day, day, 1, wide)
            if scope and scope["lo"] <= day <= scope["hi"]:
                symbols.update(
                    s
                    for s in scope["symbols"]
                    if s[:2] in markets and s[:2] in scope["markets"]
                )
        return symbols

    ids = sorted(visible("日线") & visible("交易状态"))
    counts = {"day": day, "up": 0, "down": 0, "known": 0, "total": len(ids)}
    if not ids:
        return counts

    def read(table, sql):
        return db.facts(table, sql, [ids, day], symbols=ids, lo=day, hi=day)

    closes = {
        r["symbol"]: r["closing"]
        for r in read(
            "daily_bar",
            "SELECT symbol,closing FROM daily_bar WHERE symbol=ANY(?) AND day=? AND adjust='none'",
        )
    }
    for r in read(
        "security_status",
        """SELECT symbol,limit_up,limit_down FROM security_status
        WHERE symbol=ANY(?) AND business_date=? AND suspended=false
        AND limit_up IS NOT NULL AND limit_down IS NOT NULL""",
    ):
        price = closes.pop(r["symbol"], None)
        if (
            price
            and 0 < r["limit_down"] < r["limit_up"]
            and r["limit_down"] <= price <= r["limit_up"]
        ):
            counts["known"] += 1
            counts["up"] += int(price == r["limit_up"])
            counts["down"] += int(price == r["limit_down"])
    return counts

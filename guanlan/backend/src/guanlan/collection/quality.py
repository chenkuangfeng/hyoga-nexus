"""在全市场日线计划内检查本地股日和字段覆盖。明细按需构建，后台只缓存计数。"""

import json
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from hashlib import sha256

from psycopg.types.json import Jsonb

from ..market.windows import ZONE, cutoff
from . import query
from .input_checks import DAILY, FIELDS, FIN_LABELS, checks, reports, statuses
from .tables import table_name

POINTS = {"股本": "total_shares", "指标": "report_period"}


def scope_for(db, lower=None, upper=None, page=1):
    """附加数据集仅在已配置的证券、市场和日期范围内检查。"""
    scope = query.browse_scope(db, "日线", "", lower, upper, page, universe=True)
    if not scope:
        return None
    scope["hi"] = min(scope["hi"], cutoff(datetime.now(ZONE)))
    scope["symbols"] = set(scope["symbols"])
    scope["limits"] = {}
    for ds in (*FIELDS, *POINTS):
        limits = {}
        for wide in (True, False):
            sub = query.browse_scope(db, ds, "", lower, upper, page, universe=wide)
            if not sub:
                continue
            allowed = set(sub["symbols"]) if sub["symbols"] else scope["symbols"]
            for code in scope["symbols"] & allowed:
                if code[:2] in sub["markets"]:
                    limits[code] = min(limits.get(code, date.max), sub["lo"])
        scope["limits"][ds] = limits
    # 日期区间、配置或名录变化后不复用旧摘要。
    key = [
        "quant-inputs-v1",
        scope["lo"],
        scope["hi"],
        sorted(scope["symbols"]),
        scope["limits"],
    ]
    scope["key"] = sha256(
        json.dumps(key, default=str, sort_keys=True).encode()
    ).hexdigest()
    return scope


def _observations(db, ds, codes, lo, hi):
    """一次查询一批证券，按股日去重，零值计作有效。技术预热按历史实收根数判断。"""
    if not codes or lo > hi:
        return {}
    table = table_name(ds)
    day = "day" if ds == "日线" else "business_date"
    flags = checks(ds)
    condition = "AND adjust='none'" if ds == "日线" else ""
    sql = f'SELECT symbol,{day} AS dt,{flags} FROM "{table}" WHERE symbol=ANY(%s) AND {day} BETWEEN %s AND %s {condition} GROUP BY symbol,{day}'
    rows = db.facts(table, sql, (codes, lo, hi), symbols=codes, lo=lo, hi=hi)
    return {
        (r["symbol"], r["dt"]): tuple(v for k, v in r.items() if k.startswith("f"))
        for r in rows
    }


def inspect(db, scope, codes, detail=False):
    """按挂牌段和交易日历检查。仅单股明细返回逐日状态，不返回额外数据集的原始值。"""
    if not codes:
        return {}
    lo, hi = scope["lo"], scope["hi"]
    markets = sorted({s[:2] for s in codes})
    calendar = defaultdict(dict)
    for r in db.execute(
        """SELECT market,business_date,is_open FROM trade_calendar
            WHERE market=ANY(%s) AND business_date BETWEEN %s AND %s""",
        (markets, lo, hi),
    ):
        calendar[r["market"]][r["business_date"]] = r["is_open"]
    periods = defaultdict(list)
    for r in db.execute(
        """SELECT DISTINCT ON (symbol,list_date) symbol,list_date,delist_date FROM security_master
        WHERE symbol=ANY(%s) AND (list_date IS NOT NULL OR delist_date IS NOT NULL)
        ORDER BY symbol,list_date,business_date DESC,id DESC""",
        (codes,),
    ):
        periods[r["symbol"]].append((r["list_date"] or lo, r["delist_date"] or hi))
    status = statuses(db, codes, lo, hi)
    financial = reports(
        db, [code for code in codes if code in scope["limits"]["指标"]], hi
    )
    facts = {"日线": _observations(db, "日线", codes, lo, hi)}
    points = defaultdict(dict)
    prior = {}
    for ds, limits in scope["limits"].items():
        eligible = [s for s in codes if s in limits and limits[s] <= hi]
        if not eligible:
            continue
        if ds == "指标":
            continue
        if ds in POINTS:
            for r in db.execute(
                f"""SELECT symbol,max(business_date) AS latest FROM "{table_name(ds)}"
                 WHERE symbol=ANY(%s) AND business_date<=%s AND {POINTS[ds]} IS NOT NULL GROUP BY symbol""",
                (eligible, hi),
            ):
                if r["latest"] >= limits[r["symbol"]]:
                    points[r["symbol"]][ds] = str(r["latest"])
            continue
        facts[ds] = _observations(db, ds, eligible, lo, hi)
        if ds == "技术指标":
            prior = {
                r["symbol"]: r["n"]
                for r in db.facts(
                    "daily_bar",
                    "SELECT symbol,count(*) AS n FROM daily_bar WHERE symbol=ANY(?) AND day<? GROUP BY symbol",
                    (eligible, lo),
                    symbols=eligible,
                    hi=lo,
                )
            }
    by_code = defaultdict(list)
    for symbol, day in facts["日线"]:
        by_code[symbol].append(day)
    result = {}
    dates = [lo + timedelta(days=i) for i in range((hi - lo).days + 1)]
    for code in codes:
        known = calendar[code[:2]]
        active = periods[code] or [(lo, hi)]
        expected = unknown = 0
        missing = []
        matrix = []
        tail = []
        counts = defaultdict(Counter)
        n = prior.get(code, 0)
        updates = iter(financial.get(code, []))
        upcoming = next(updates, None)
        report = None
        for day in dates:
            key = (code, day)
            daily = facts["日线"].get(key)
            n += int(bool(daily))
            if not any(a <= day <= b for a, b in active) or known.get(day) is False:
                continue
            if known.get(day) is None:
                unknown += 1
                if detail:
                    matrix.append({"day": day, "status": "日历未知"})
                continue
            if status.get(key) == -1:
                if detail:
                    matrix.append({"day": day, "status": "已停牌"})
                continue
            expected += 1
            if not daily:
                missing.append(day)
            states = {"日线": "齐全" if daily else "缺失"}
            for j, label in enumerate(DAILY[1:]):
                states[label] = ("齐全" if daily[j] else "缺失") if daily else "缺日线"
            states["交易状态"] = "齐全" if status.get(key) else "缺失"
            if day >= scope["limits"]["指标"].get(code, date.max):
                # 披露当日不可用，晚于披露日的首个交易日才进入样本。
                while upcoming and upcoming[0] < day:
                    report = upcoming
                    upcoming = next(updates, None)
                if report:
                    points[code]["指标"] = str(report[1])
                states["可见财报"] = "齐全" if report else "缺失"
                for i, label in enumerate(FIN_LABELS):
                    states[label] = "齐全" if report and report[2][i] else "缺失"
            for ds, labels in FIELDS.items():
                if day < scope["limits"][ds].get(code, date.max):
                    continue
                flags = facts[ds].get(key)
                for j, label in enumerate(labels):
                    if ds == "技术指标" and not daily:
                        value = "缺日线"
                    elif n < {"MA20": 20, "MACD": 34}.get(label, 0):
                        value = "预热中"
                    elif flags and flags[j]:
                        value = "齐全"
                    elif ds == "估值" and flags and label not in ("总市值", "流通市值"):
                        value = "待核实"
                    else:
                        value = "缺失"
                    states[label] = value
            for label, v in states.items():
                counts[label][v] += 1
            tail.append((str(day), int(bool(daily)), int(bool(daily and daily[5]))))
            if detail:
                matrix.append({"day": day, "status": "交易日", "fields": states})
        metrics = {
            label: [
                c["齐全"],
                c["齐全"] + c["缺失"] + c["缺日线"],
                c["待核实"],
                c["预热中"],
            ]
            for label, c in counts.items()
        }
        values = by_code[code]
        result[code] = {
            "expected": expected,
            "unknown": unknown,
            "missing": missing[::-1],
            "records": len(values),
            "first": min(values, default=None),
            "last": max(values, default=None),
            "metrics": metrics,
            "points": {
                ds: points[code].get(ds) for ds in POINTS if code in scope["limits"][ds]
            },
            "recent": tail[-30:],
            "matrix": matrix[::-1],
        }
    return result


def compact(row):
    """缓存限定为统计摘要，保留最近三十个股日的覆盖标记供热力图使用。"""
    checks = row["metrics"]
    issues = [name for name, (good, total, _, _) in checks.items() if good < total]
    uncertain = row["unknown"] or any(v[2] for v in checks.values())
    good = sum(v[0] for v in checks.values())
    total = sum(v[1] for v in checks.values())
    return {
        "metrics": checks,
        "unknown": row["unknown"],
        "recent": row["recent"],
        "issues": issues,
        "uncertain": bool(uncertain),
        "score": round(100 * good / total, 2) if total else None,
    }


def aggregate(rows):
    """仅汇总合格数和应有数，不把股票百分比简单平均。"""
    fields = defaultdict(lambda: [0, 0, 0, 0])
    timeline = defaultdict(lambda: [0, 0, 0])
    unknown = bad = timely = eligible = 0
    for row in rows:
        m = row["metrics"]
        if m["recent"]:
            eligible += 1
            timely += m["recent"][-1][1]
        unknown += m["unknown"]
        bad += bool(m["issues"] or m["uncertain"])
        for label, counts in m["metrics"].items():
            for i, value in enumerate(counts):
                fields[label][i] += value
        for day, received, amount in m["recent"]:
            timeline[day][0] += received
            timeline[day][1] += 1
            timeline[day][2] += amount
    return {
        "fields": fields,
        "unknown": unknown,
        "bad": bad,
        "timely": [timely, eligible],
        "checked": len(rows),
        "timeline": [
            {"day": k, "daily": v[0], "expected": v[1], "amount": v[2]}
            for k, v in sorted(timeline.items())[-30:]
        ],
    }


def cached(db, scope):
    """缓存只对当前同一计划开放。"""
    if not scope:
        return []
    return db.execute(
        """SELECT s.symbol,a.name,a.market,s.metrics,s.checked_at
         FROM security_quality_summary s JOIN a_share a USING(symbol)
         WHERE s.scope=%s AND s.symbol=ANY(%s)""",
        (scope["key"], list(scope["symbols"])),
    ).fetchall()


def scan(cfg):
    """按批发布检查结果。会话锁防重复运行，批次间释放事务和文件视图。"""
    from . import source_snapshot
    from .monitor import report

    with cfg.db() as guard:
        if not guard.execute("SELECT pg_try_advisory_lock(7323,25) AS ok").fetchone()[
            "ok"
        ]:
            return
        guard.commit()
        source_snapshot.scan(cfg)
        scope = scope_for(guard)
        if not scope:
            guard.execute("DELETE FROM security_quality_summary")
            return
        key = scope["key"]
        codes = scope["symbols"]
        start = guard.execute("SELECT clock_timestamp() AS t").fetchone()["t"]
        dirty = sorted(codes)
        guard.commit()
        for offset in range(0, len(dirty), 32):
            with cfg.db() as db:
                batch = dirty[offset : offset + 32]
                if (scope_for(db) or {}).get("key") != key:
                    return
                data = inspect(db, scope, batch)
                with db.cursor() as cur:
                    cur.executemany(
                        """INSERT INTO security_quality_summary VALUES (%s,%s,%s,%s)
                        ON CONFLICT (symbol) DO UPDATE SET scope=excluded.scope,
                        checked_at=excluded.checked_at,metrics=excluded.metrics""",
                        [
                            (code, key, start, Jsonb(compact(row)))
                            for code, row in data.items()
                        ],
                    )
        with cfg.db() as db:
            current = scope_for(db)
            if not current or current["key"] != key:
                return
            db.execute("DELETE FROM security_quality_summary WHERE scope<>%s", (key,))
            summary = aggregate(cached(db, scope))
            if summary["checked"] != len(codes):
                return
            summary.pop("timeline")
            stats = report(db)
            summary["sizes"] = {r["dataset"]: r["bytes"] for r in stats}
            db.execute(
                """INSERT INTO dataset_quality_summary VALUES (%s,%s,%s,%s)
                ON CONFLICT(day) DO UPDATE SET scope=excluded.scope,checked_at=excluded.checked_at,metrics=excluded.metrics""",
                (start.astimezone(ZONE).date(), key, start, Jsonb(summary)),
            )


def sectors(db, codes):
    """按名录上市板块、每个已采集行业的最近一次成员快照生成交集。"""
    result = defaultdict(set)
    if not codes:
        return result
    for row in db.execute(
        """SELECT DISTINCT ON (symbol) symbol,board
        FROM security_master WHERE symbol=ANY(%s) AND business_date<=%s
        ORDER BY symbol,business_date DESC,updated_at DESC,id DESC""",
        (list(codes), datetime.now(ZONE).date()),
    ):
        if row["board"]:
            result["板块 · " + row["board"]].add(row["symbol"])
    for row in db.execute(
        """WITH periods AS (
        SELECT subject,max(business_date) AS day FROM public_ths_industry_members
        WHERE provider='ths' AND business_date<=%s GROUP BY subject)
        SELECT DISTINCT p.subject,a.symbol FROM periods p
        JOIN public_ths_industry_members m ON m.provider='ths' AND m.subject=p.subject AND m.business_date=p.day
        JOIN a_share a ON split_part(a.symbol,'.',2)=lpad(m.record_id,6,'0')
        WHERE a.symbol=ANY(%s) AND m.record_id ~ '^[0-9]{1,6}$'""",
        (datetime.now(ZONE).date(), list(codes)),
    ):
        result["行业 · " + row["subject"]].add(row["symbol"])
    return result


def overview(db, market="", watch=False, sector=""):
    """读取最近完成或分批发布的统计。历史趋势为历次全市场计划口径。"""
    scope = scope_for(db)
    codes = set(scope["symbols"]) if scope else set()
    if market:
        codes = {s for s in codes if s[:2] == market}
    if watch:
        codes.intersection_update(
            r["symbol"] for r in db.execute("SELECT symbol FROM watchlist_item")
        )
    sectors_by_name = sectors(db, codes)
    if sector:
        codes &= sectors_by_name.get(sector, set())
    rows = [r for r in cached(db, scope) if r["symbol"] in codes]
    risk = [r for r in rows if r["metrics"]["issues"] or r["metrics"]["uncertain"]]
    risk.sort(
        key=lambda r: (
            r["metrics"]["score"] is None,
            r["metrics"]["score"],
            r["symbol"],
        )
    )
    history = (
        db.execute("""SELECT day,metrics,checked_at FROM dataset_quality_summary
        ORDER BY day DESC LIMIT 90""").fetchall()
        if scope and not market and not watch and not sector
        else []
    )
    tasks = db.execute("""SELECT id,coalesce(schedule_code,'单股') AS code,state,progress
         FROM job WHERE kind='collection' AND state IN ('queued','running') ORDER BY id DESC LIMIT 12""").fetchall()
    active = db.execute("""SELECT EXISTS(SELECT FROM pg_locks WHERE locktype='advisory'
        AND classid=7323 AND objid=25 AND granted AND database=(SELECT oid FROM pg_database WHERE datname=current_database())) AS running""").fetchone()
    return dict(
        **aggregate(rows),
        total=len(codes),
        sectors=sorted(sectors_by_name),
        configured=bool(scope),
        history=history[::-1],
        risk=[
            dict(symbol=r["symbol"], name=r["name"], **r["metrics"]) for r in risk[:8]
        ],
        tasks=tasks,
        running=active["running"],
        lo=scope and scope["lo"],
        hi=scope and scope["hi"],
        updated=max((r["checked_at"] for r in rows), default=None),
    )

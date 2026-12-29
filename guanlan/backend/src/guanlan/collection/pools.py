"""仅解析本地授权范围，不触发外部数据请求。"""

from collections import defaultdict
from datetime import date, timedelta

from ..market.windows import start_date
from .catalog import PUBLIC, resolve_targets
from .tables import table_name


def layer(ds):
    """层级只作建议，不能隐式授予全市场权限。"""
    if ds in PUBLIC:
        return 1
    if ds in {"日线", "复权因子", "股本", "交易状态", "行情快照"}:
        return 2
    if (
        ds
        in {
            "分钟",
            "盘口档位",
            "逐笔成交",
            "利润表",
            "资产负债表",
            "现金流量表",
            "财报头",
            "财报原项",
            "分部经营",
            "研报预测",
            "文件",
            "调研",
        }
        or "新闻" in ds
        or "问答" in ds
    ):
        return 4
    return 3


def events(db, end, lower=None):
    """逐市场按交易日计数。日历缺失时仍纳入当天上榜及待结算记录。"""
    starts = {}
    for row in db.execute(
        """SELECT market,array_agg(business_date ORDER BY business_date DESC) days
        FROM trade_calendar WHERE is_open AND business_date BETWEEN %s AND %s GROUP BY market""",
        (end - timedelta(days=90), end),
    ):
        starts[row["market"]] = row["days"]

    def since(m, n):
        days = starts.get(m, [])
        return lower or (days[min(n, len(days)) - 1] if days else end)

    listed = defaultdict(list)
    for row in db.execute(
        """SELECT DISTINCT market,security_id,business_date FROM lhb_event
        WHERE business_date BETWEEN %s AND %s ORDER BY business_date""",
        (lower or end - timedelta(days=90), end),
    ):
        if row["business_date"] >= since(row["market"], 20):
            listed[row["security_id"]].append(row["business_date"])
    picks = set()
    for row in db.execute(
        """SELECT market,day,settlement IS NULL pending,payload->'selected' items
        FROM dragon_report WHERE day<=%s AND (settlement IS NULL OR day>=%s)""",
        (end, lower or end - timedelta(days=90)),
    ):
        if row["pending"] or row["day"] >= since(row["market"], 10):
            picks.update(x["symbol"] for x in row["items"])
    return listed, picks


def windows(days, lo, hi):
    """前 90 自然日供技术指标预热，后 30 日覆盖跟踪期，合并相邻窗口。"""
    result = []
    for day in sorted(days):
        a, b = max(lo, day - timedelta(days=90)), min(hi, day + timedelta(days=30))
        if a > b:
            continue
        if result and a <= result[-1][1] + timedelta(days=1):
            a = result.pop()[0]
        result.append((a, b))
    return result


def board(db, rule, end):
    """用本地最近成员快照与 A 股名录匹配证券，空快照不回落到自选。"""
    table = table_name(rule["kind"])
    rows = db.facts(
        table,
        f"""SELECT record_id FROM "{table}" WHERE subject=%s AND business_date=(
        SELECT max(business_date) FROM "{table}" WHERE subject=%s AND business_date<=%s)""",
        [rule["board"], rule["board"], end],
        lo=date.min,
        hi=end,
    )
    codes = [str(r["record_id"]).zfill(6) for r in rows]
    return {
        r["symbol"]
        for r in db.execute(
            "SELECT symbol FROM a_share WHERE right(symbol,6)=ANY(%s)", (codes,)
        )
    }


def resolve(db, plan, watch, end, *, fill=None, browse=False, shared=None):
    """解析数据集目标及日线历史窗口。无规则时完全沿用旧计划。"""
    rules = plan.get("rules", {})
    if not rules:
        return resolve_targets(plan, watch), {}
    output = []
    ranges = {}
    cache = {}
    for ds in plan["datasets"]:
        rule = rules.get(ds, {})
        scope = rule.get("scope", "inherit")
        sub = {**plan, "datasets": [ds], "source": rule.get("source") or plan["source"]}
        if scope == "inherit":
            output.extend(resolve_targets(sub, watch))
            continue
        symbols = set(watch) if scope in ("watch", "union") else set()
        if scope == "stocks":
            symbols.update(rule["stocks"])
        if scope == "board":
            symbols.update(board(db, rule, end))
        if scope in ("dragon", "union", "picks"):
            lo = start_date(end, rule.get("years") or plan["years"])
            history = fill == ds == "日线" and scope != "picks"
            key = lo if browse or history else None
            if key not in cache:
                cache[key] = events(db, end, key)
            listed, picks = cache[key]
            if scope != "picks":
                if history:
                    for symbol, days in listed.items():
                        if symbol not in symbols and symbol not in picks:
                            ranges[symbol] = windows(days, lo, end)
                symbols.update(listed)
            symbols.update(picks)
        if shared is not None and scope not in ("watch", "inherit"):
            shared[ds] = (set(listed) | picks) if scope == "union" else symbols
        output.extend(
            resolve_targets({**sub, "symbols": sorted(symbols), "markets": []}, [])
        )
    return output, ranges


def follow_today(db, now, managed=None):
    """仅在已启用动态计划存在时检查增量。忙碌计划下轮再试，同日同一批不重复排队。"""
    import hashlib

    from .engine import enqueue
    from .plans import category

    managed = managed or {}
    plans = db.execute("""SELECT code,enabled,schedule_config->'collection' plan FROM schedule_task
        WHERE schedule_config->'collection'->'rules' IS NOT NULL
        AND NOT EXISTS(SELECT FROM job WHERE schedule_code=code AND state IN ('queued','running'))
        ORDER BY code FOR UPDATE SKIP LOCKED""").fetchall()
    if not plans:
        return
    # 只跟进今天新发布的名单，历史待结算标的由常规定时任务维护。
    today = {
        r["security_id"]
        for r in db.execute(
            "SELECT DISTINCT security_id FROM lhb_event WHERE business_date=%s",
            (now.date(),),
        )
    }
    picks = {
        item["symbol"]
        for row in db.execute(
            "SELECT payload->'selected' items FROM dragon_report WHERE day=%s",
            (now.date(),),
        )
        for item in row["items"]
    }
    if not today and not picks:
        return
    for row in plans:
        plan = row["plan"]
        targets = {}
        for ds, rule in plan["rules"].items():
            if managed.get(category(row["code"], ds), row["enabled"]) and rule[
                "scope"
            ] in ("dragon", "union", "picks"):
                targets[ds] = sorted(
                    picks if rule["scope"] == "picks" else today | picks
                )
        if not any(targets.values()):
            continue
        code = row["code"]
        key = (
            f"pool:{code}:{now.date()}:"
            + hashlib.sha256(repr(targets).encode()).hexdigest()[:20]
        )
        for prev in db.execute(
            """SELECT payload->'resolved' targets FROM job
            WHERE schedule_code=%s AND payload->>'end'=%s AND payload ? 'resolved'
            AND state IN ('partial','succeeded','failed','cancelled')""",
            (code, str(now.date())),
        ):
            for ds, _, stocks in prev["targets"]:
                if ds in targets:
                    targets[ds] = sorted(set(targets[ds]) - set(stocks))
        for group in sorted({category(code, d) for d, v in targets.items() if v}):
            narrowed = {
                d: v for d, v in targets.items() if v and category(code, d) == group
            }
            if enqueue(
                db,
                code,
                key + ":" + group,
                "scheduled",
                now=now,
                follow=narrowed,
                only=list(narrowed),
                plan_code=group,
            ):
                # 同一执行器只允许一个在途任务。余下项目在下一轮扣除历史范围后继续。
                break


def estimate(db, plan, end):
    """用游标首尾近似覆盖，按每日一条折算规模；稀疏、分页和盘中频次可能偏离。"""
    from .engine import _read_cursors
    from .feeds import QUOTE_BATCH_SIZE

    watch = [r["symbol"] for r in db.execute("SELECT symbol FROM watchlist_item")]
    if plan.get("exchanges"):
        watch = [
            r["symbol"]
            for r in db.execute(
                "SELECT symbol FROM a_share WHERE market=ANY(%s)", (plan["exchanges"],)
            )
        ]
    rows = {
        ds: {"stocks": 0, "covered": 0, "requests": 0, "added": 0}
        for ds in plan["datasets"]
    }
    for ds, m, group in resolve(db, plan, watch, end)[0]:
        row = rows[ds]
        years = plan.get("rules", {}).get(ds, {}).get("years") or plan["years"]
        lo = start_date(end, years)
        cursors = _read_cursors(db, ds, m, group)
        row["stocks"] += len(group)
        if ds == "行情快照" and m != "HK":
            row["requests"] += (len(group) + QUOTE_BATCH_SIZE - 1) // QUOTE_BATCH_SIZE
        elif ds not in ("技术指标", "筹码分布"):
            row["requests"] += len(group) or 1
        for s in group or [""]:
            a, b = cursors.get(s, (None, None))
            span = max(0, (min(b, end) - max(a, lo)).days + 1) if a and b else 0
            row["covered"] += int(span > 0)
            row["added"] += (
                1 if ds == "行情快照" else round(((end - lo).days + 1 - span) * 0.66)
            )
    return rows

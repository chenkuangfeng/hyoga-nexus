"""仅解析本地授权范围，不触发外部数据请求。"""

from collections import defaultdict
from datetime import date

from ..market.windows import start_date
from .catalog import PUBLIC, available_markets, resolve_targets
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


def settings(db):
    """按当前事务读取全局窗口，不跨任务缓存。"""
    return db.execute("SELECT pick_days FROM collection_settings").fetchone()


def pool_options(rule, windows):
    """返回上榜天数、精选天数、待结算、自选。旧枚举维持原授权范围。"""
    scope = rule.get("scope", "inherit")
    if scope == "mix":
        pools = rule["pools"]
        return (
            rule.get("dragon_days", 5) if "dragon" in pools else 0,
            windows["pick_days"] if "picks" in pools else 0,
            "pending" in pools,
            "watch" in pools,
        )
    return (
        rule.get("dragon_days", 5) if scope in ("dragon", "union") else 0,
        windows["pick_days"] if scope in ("dragon", "union", "picks") else 0,
        scope in ("dragon", "union", "picks"),
        scope in ("watch", "union"),
    )


def events(db, end, lower=None, dragon_days=None, pick_days=None, pending=True):
    """按各市场最近 N 个开市日取名单，缺日历只认当日。历史查询显式传入起点。"""
    if dragon_days is None or pick_days is None:
        config = settings(db)
        if dragon_days is None:
            dragon_days = 5
        if pick_days is None:
            pick_days = config["pick_days"]
    starts = {}
    if lower is None and (dragon_days or pick_days):
        for row in db.execute(
            """SELECT market,array_agg(business_date ORDER BY business_date DESC) days
            FROM (SELECT market,business_date,row_number() OVER (
                PARTITION BY market ORDER BY business_date DESC) AS n
                FROM trade_calendar WHERE is_open AND business_date<=%s) calendar
            WHERE n<=%s GROUP BY market""",
            (end, max(dragon_days, pick_days)),
        ):
            starts[row["market"]] = row["days"]

    # 只计实际开市日，防止休市日的错误披露混进窗口。
    windows_by_market = {
        (market, count): set(days[:count])
        for market, days in starts.items()
        for count in (dragon_days, pick_days)
    }

    def within(market, day, count):
        if lower is not None:
            return day >= lower
        dates = windows_by_market.get((market, count))
        return day in dates if dates else day == end

    earliest = lower or min((days[-1] for days in starts.values()), default=end)
    listed = defaultdict(list)
    if dragon_days:
        for row in db.execute(
            """SELECT DISTINCT market,security_id,business_date FROM lhb_event
            WHERE business_date BETWEEN %s AND %s ORDER BY business_date""",
            (earliest, end),
        ):
            if within(row["market"], row["business_date"], dragon_days):
                listed[row["security_id"]].append(row["business_date"])
    picks = set()
    if pick_days or pending:
        for row in db.execute(
            """SELECT market,day,settlement IS NULL pending,payload->'selected' items
            FROM dragon_report WHERE day<=%s AND ((%s AND settlement IS NULL) OR (%s AND day>=%s))""",
            (end, pending, bool(pick_days), earliest),
        ):
            if (pending and row["pending"]) or (
                pick_days and within(row["market"], row["day"], pick_days)
            ):
                picks.update(x["symbol"] for x in row["items"])
    return listed, picks


def board(db, rule, end):
    """用本地最近成员快照与 A 股名录匹配证券，空快照不回落到自选。"""
    if rule["kind"] not in ("同花顺行业成员", "同花顺概念成员"):
        return set()
    table = table_name(rule["kind"])
    rows = db.facts(
        table,
        f"""SELECT record_id FROM "{table}" WHERE provider='ths' AND subject=%s AND business_date=(
        SELECT max(business_date) FROM "{table}" WHERE provider='ths' AND subject=%s AND business_date<=%s)""",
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


def _rotation(db, ds, end, excluded, browse):
    """仅显式启用时轮换。浏览可查已授权名录，执行仅补 50 只，优先尚未覆盖的证券。"""
    from .catalog import markets

    if ds not in ("同花顺个股行业", "同花顺个股概念"):
        raise ValueError("invalid_input")
    supported = markets("ths", ds)
    if browse:
        return {
            r["symbol"]
            for r in db.execute(
                "SELECT symbol FROM a_share WHERE market=ANY(%s)", (supported,)
            )
        }
    return {
        r["symbol"]
        for r in db.execute(
            f"""WITH observed AS (
             SELECT symbol,max(business_date) AS day FROM {table_name(ds)}
             WHERE provider='ths' GROUP BY symbol)
            SELECT a.symbol FROM a_share a LEFT JOIN observed o USING(symbol)
            WHERE a.market=ANY(%s) AND NOT (a.symbol=ANY(%s::text[]))
            AND (a.list_date IS NULL OR a.list_date<=%s)
            AND (o.day IS NULL OR o.day<%s)
            ORDER BY o.day NULLS FIRST, md5(a.symbol || %s), a.symbol LIMIT 50""",
            (supported, sorted(excluded), end, end, str(end)),
        )
    }


def _market_roster(db, market, end):
    """按交易所读取本地已上市股票。港股用最新证券记录判定退市，空名录不回退自选。"""
    if market == "HK":
        rows = db.execute(
            """SELECT symbol FROM (
                SELECT DISTINCT ON (symbol) symbol,list_date,delist_date
                FROM security_master
                WHERE market='HK' AND symbol ~ '^HK[.][0-9]{5}$' AND business_date<=%s
                ORDER BY symbol,business_date DESC,updated_at DESC,id DESC
            ) latest WHERE (list_date IS NULL OR list_date<=%s)
                AND (delist_date IS NULL OR delist_date>%s) ORDER BY symbol""",
            (end, end, end),
        )
    else:
        rows = db.execute(
            """SELECT symbol FROM a_share WHERE market=%s
                AND (list_date IS NULL OR list_date<=%s) ORDER BY symbol""",
            (market, end),
        )
    return [r["symbol"] for r in rows]


def resolve(db, plan, watch, end, *, browse=False, shared=None):
    """正常执行和补齐共用当前名单，仅数据浏览允许查询历史名单。无规则时完全沿用旧计划。"""
    rules = plan.get("rules", {})
    if not rules:
        return resolve_targets(plan, watch), {}
    output = []
    ranges = {}
    cache = {}
    config = settings(db)
    for ds in plan["datasets"]:
        rule = rules.get(ds, {})
        scope = rule.get("scope", "inherit")
        sub = {**plan, "datasets": [ds], "source": rule.get("source") or plan["source"]}
        if scope == "market":
            # 名录只在当前解析中共享。按数据集限制市场，执行时使用派发冻结的 resolved。
            for market in available_markets(sub["source"], ds):
                if market not in cache:
                    cache[market] = _market_roster(db, market, end)
                roster = cache[market]
                if roster:
                    output.append((ds, market, roster))
                    if shared is not None:
                        shared.setdefault(ds, set()).update(roster)
            continue
        if scope == "inherit":
            output.extend(resolve_targets(sub, watch))
            continue
        dragon_days, pick_days, pending, include_watch = pool_options(rule, config)
        symbols = set(watch) if include_watch else set()
        dynamic = set()
        if scope == "stocks":
            symbols.update(rule["stocks"])
        if scope == "board":
            symbols.update(board(db, rule, end))
        if dragon_days or pick_days or pending:
            lo = start_date(end, rule.get("years") or plan["years"])
            lower = lo if browse else None
            key = (lower, dragon_days, pick_days, pending)
            if key not in cache:
                cache[key] = events(db, end, *key)
            listed, picks = cache[key]
            dynamic = set(listed) | picks
            symbols.update(dynamic)
        if scope == "mix" and "rotation" in rule.get("pools", []):
            batch = _rotation(db, ds, end, symbols, browse)
            symbols.update(batch)
            dynamic.update(batch)
        if shared is not None and scope in ("stocks", "board"):
            shared[ds] = symbols
        elif shared is not None and dynamic:
            shared[ds] = dynamic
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
    picks, unsettled = set(), set()
    for report in db.execute(
        "SELECT payload->'selected' items,settlement IS NULL pending FROM dragon_report WHERE day=%s",
        (now.date(),),
    ):
        stocks = {item["symbol"] for item in report["items"]}
        picks.update(stocks)
        if report["pending"]:
            unsettled.update(stocks)
    if not today and not picks:
        return
    config = settings(db)
    for row in plans:
        plan = row["plan"]
        targets = {}
        for ds, rule in plan["rules"].items():
            if not managed.get(category(row["code"], ds), row["enabled"]):
                continue
            dragon_days, pick_days, pending, _ = pool_options(rule, config)
            if dragon_days or pick_days or pending:
                targets[ds] = sorted(
                    (today if dragon_days else set())
                    | (picks if pick_days else set())
                    | (unsettled if pending else set())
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
                operation="history",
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

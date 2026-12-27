"""按市场日期对齐只读本地事实，以三值逻辑判断自选证券。"""

from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from math import ceil
from operator import eq, ge, gt, le, lt

from psycopg import Connection

from ..collection.indicators import chips, technical
from ..collection.tables import table_name
from ..market.windows import ZONE
from ..watchlist import _latest_collected_names
from .catalog import METRICS, Logic, Rule, Screen

OPS = {"gt": gt, "ge": ge, "lt": lt, "le": le, "eq": eq, "above": gt, "below": lt}
AGGREGATES = {
    "资金分档",
    "股东机构",
    "股东增减持",
    "六类池",
    "龙虎榜",
    "回购",
    "股份解禁",
}


def combine(logic: Logic, values: list[bool | None]) -> bool | None:
    """已确定为假的合取、已确定为真的析取不受未知项影响。"""
    decisive = logic == "any"
    if decisive in values:
        return decisive
    return None if None in values else not decisive


def evaluate(
    rule: Rule, series: dict, rank: tuple[int, int] | None = None
) -> bool | None:
    """时间序列按最新在前。交叉比较相邻两日，均量基准排除当日。"""
    xs = series[rule.field]
    n = rule.days
    if rule.op == "top":
        return rank[0] <= ceil(rank[1] * rule.value / 100) if rank else None
    if rule.op in ("high", "low", "multiple"):
        window = xs[: n + int(rule.op == "multiple")]
        if len(window) < n + int(rule.op == "multiple") or None in window:
            return None
        if rule.op == "multiple":
            base = sum(window[1:]) / n
            return xs[0] >= base * rule.value if base > 0 else None
        return xs[0] > max(window[1:]) if rule.op == "high" else xs[0] < min(window[1:])
    ys = series[rule.other] if rule.other else [rule.value] * n

    def check(i):
        if i >= len(xs) or i >= len(ys) or xs[i] is None or ys[i] is None:
            return None
        if rule.op == "between":
            return rule.value <= xs[i] <= rule.upper
        if rule.op in ("cross_up", "cross_down"):
            if (
                i + 1 >= len(xs)
                or i + 1 >= len(ys)
                or xs[i + 1] is None
                or ys[i + 1] is None
            ):
                return None
            if rule.op == "cross_up":
                return xs[i] > ys[i] and xs[i + 1] <= ys[i + 1]
            return xs[i] < ys[i] and xs[i + 1] >= ys[i + 1]
        return OPS[rule.op](xs[i], ys[i])

    return combine(rule.mode, [check(i) for i in range(n)])


def board_members(db: Connection) -> dict[str, set[str]]:
    """匹配自选或本地 A 股名录与最新成分的交集，公开板块的六位代码不匹配港股。"""
    result = defaultdict(set)
    for ds in ("行业成员", "概念成员", "指数成分权重"):
        for r in db.execute(
            f"""WITH recent AS (
          SELECT subject,max(business_date) AS day FROM "{table_name(ds)}"
          WHERE business_date<=%s GROUP BY subject)
          SELECT DISTINCT t.subject,w.symbol FROM "{table_name(ds)}" t
          JOIN recent r ON t.subject=r.subject AND t.business_date=r.day
          JOIN (SELECT symbol,market FROM watchlist_item UNION SELECT symbol,market FROM a_share) w ON w.market<>'HK' AND split_part(w.symbol,'.',2)=
            CASE WHEN t.record_id ~ '^[0-9]{{1,6}}$' THEN lpad(t.record_id,6,'0') END""",
            (datetime.now(ZONE).date(),),
        ):
            result[ds + " · " + r["subject"]].add(r["symbol"])
    return result


def _load(db, dataset, fields, symbols, days):
    """只投影白名单字段。快照按日聚合，报告按业务日去重并取最近一期。"""
    daily = METRICS[fields[0]].daily
    column = "day" if dataset == "日线" else "business_date"
    parts = [f'({METRICS[key].expression}) AS "{key}"' for key in fields]
    lower = "AND " + column + ">=%s" if daily else ""
    params = (symbols, days[0], days[-1]) if daily else (symbols, days[0])
    source = (
        f'FROM "{table_name(dataset)}" WHERE symbol=ANY(%s) AND {column}<=%s {lower}'
    )
    if dataset == "日线":
        source += " AND adjust='none'"
    if dataset in AGGREGATES:
        source += " GROUP BY symbol,business_date"
    elif dataset != "日线":
        # 多口径并存时优先滚动估值，其余取同业务日最近写入的一条。
        order = "(basis='TTM/MRQ') DESC NULLS LAST," if dataset == "估值" else ""
        source = f"FROM (SELECT DISTINCT ON(symbol,business_date) * {source} ORDER BY symbol,business_date,{order} updated_at DESC,id DESC) facts"
    sql = f"SELECT symbol,{column} AS day,{','.join(parts)} {source}"
    if not daily:
        sql = (
            f"SELECT DISTINCT ON(symbol) * FROM ({sql}) result ORDER BY symbol,day DESC"
        )
    rows = defaultdict(dict)
    for r in db.execute(sql, params):
        rows[r["symbol"]][r["day"]] = r
    for symbol in symbols:
        records = rows[symbol]
        dates = days if daily else list(records)
        for key in fields:
            factor = 100 if METRICS[key].unit == "%" else 1
            values = []
            for day in dates:
                val = records.get(day, {}).get(key)
                values.append(
                    float(val * factor)
                    if val is not None and Decimal(val).is_finite()
                    else None
                )
            yield symbol, key, values or [None], dates[0] if dates else None


def _derived(db, dataset, fields, symbols, days):
    """按股票分批预热递推指标，均线和布林带只需要窗口前 19 条日线。"""
    rolling = all(k.startswith(("ma5", "ma10", "ma20", "boll")) for k in fields)
    chip = dataset == "筹码分布"
    limit = len(days) + 119 if chip else len(days) + 19 if rolling else None
    for i in range(0, len(symbols), 64):
        batch = symbols[i : i + 64]
        bars = defaultdict(list)
        for row in db.execute(
            """SELECT s AS symbol,b.* FROM unnest(%s::text[]) s
            CROSS JOIN LATERAL (SELECT day,closing::float8,high::float8,low::float8,opening::float8,turnover::float8
            FROM daily_bar WHERE symbol=s AND day<=%s AND adjust='none'
            ORDER BY day DESC LIMIT %s) b ORDER BY s,day""",
            (batch, days[0], limit),
        ):
            bars[row["symbol"]].append(row)
        for symbol in batch:
            seq = bars[symbol]
            computed = chips(seq, output_from=days[-1]) if chip else technical(seq)
            values = {
                b["day"]: v for b, v in zip(seq, computed) if b["day"] >= days[-1]
            }
            for key in fields:
                factor = 100 if METRICS[key].unit == "%" else 1
                yield (
                    symbol,
                    key,
                    [
                        values[d][key] * factor if key in values.get(d, {}) else None
                        for d in days
                    ],
                    days[0],
                )


def _eligibility(db, spec, symbols, day):
    """只按基准日状态排除；无明确标记时用同日腾讯简称识别 ST，缺资料保留为未知。"""
    if not (spec.exclude_st or spec.exclude_suspended):
        return dict.fromkeys(symbols, True)
    status = dict.fromkeys(symbols)
    for row in db.execute(
        """SELECT symbol,suspended,
        CASE WHEN upper(trim(risk_tag)) IN ('1','ST','*ST','SST','S*ST') THEN true
             WHEN upper(trim(risk_tag)) IN ('0','NORMAL','正常') THEN false
             WHEN provider='tencent' AND nullif(trim(extra->>'quote_name'),'') NOT IN ('-','--')
                THEN upper(trim(extra->>'quote_name')) ~ '^S?[*]?ST'
        END AS st FROM security_status WHERE symbol=ANY(%s) AND business_date=%s""",
        (symbols, day),
    ):
        flags = [
            row[key]
            for key, enabled in (
                ("st", spec.exclude_st),
                ("suspended", spec.exclude_suspended),
            )
            if enabled
        ]
        status[row["symbol"]] = (
            False if True in flags else None if None in flags else True
        )
    return status


def _fill_caps(db, fields, symbols, days, series, dates, estimated):
    """来源市值优先。缺失时按各日实际不复权收盘和当时已生效的股数推算。"""
    keys = {"market_cap": "total_shares", "float_cap": "tradable_shares"}
    wanted = keys.keys() & set(fields)
    if not wanted:
        return
    history = defaultdict(list)
    for row in db.execute(
        """SELECT symbol,business_date,total_shares,tradable_shares
        FROM share_capital WHERE symbol=ANY(%s) AND business_date<=%s ORDER BY symbol,business_date,id""",
        (symbols, days[0]),
    ):
        history[row["symbol"]].append(row)
    for symbol, records in history.items():
        for i, day in enumerate(days):
            while records and records[-1]["business_date"] > day:
                records.pop()
            if not records:
                break
            close = series[symbol]["close"][i]
            for key in wanted:
                shares = records[-1][keys[key]]
                if close and shares and shares > 0 and series[symbol][key][i] is None:
                    series[symbol][key][i] = close * float(shares)
                    if i == 0:
                        dates[symbol][key] = day
                        estimated[symbol].append(key)


def run(db: Connection, spec: Screen) -> dict:
    """按市场取当前基础股票池共同的本地日线日期轴，排名只比较同市场有值的候选。"""
    today = datetime.now(ZONE).date()
    source = "a_share" if spec.universe else "watchlist_item"
    universe = db.execute(
        f"""SELECT w.symbol,w.market,w.name FROM {source} w
      WHERE (cardinality(%s::bigint[])=0 OR EXISTS(SELECT FROM watchlist_item_group m
      WHERE m.symbol=w.symbol AND m.group_id=ANY(%s))) ORDER BY w.symbol""",
        (spec.groups, spec.groups),
    ).fetchall()
    boards = board_members(db) if spec.boards else {}
    allowed = set().union(*(boards.get(k, set()) for k in spec.boards))
    markets = defaultdict(list)
    for r in universe:
        if (not spec.markets or r["market"] in spec.markets) and (
            not spec.boards or r["symbol"] in allowed
        ):
            markets[r["market"]].append(r)
    rules = [r for b in spec.blocks for r in b.rules]
    fields = list(
        dict.fromkeys(
            ["close", "change_pct"]
            + [k for r in rules for k in (r.field, r.other) if k]
        )
    )
    datasets = defaultdict(list)
    for key in fields:
        datasets[METRICS[key].dataset].append(key)
    depth = max(
        r.days + int(r.op in ("cross_up", "cross_down", "multiple")) for r in rules
    )
    result = []
    cutoffs = {}
    for market, candidates in markets.items():
        symbols = [r["symbol"] for r in candidates]
        names = _latest_collected_names(db, symbols)
        days = [
            r["day"]
            for r in db.execute(
                f"""SELECT DISTINCT b.day FROM daily_bar b JOIN {source} w USING(symbol)
            WHERE w.market=%s AND b.day<=%s AND b.adjust='none' ORDER BY b.day DESC LIMIT %s""",
                (market, today, depth),
            )
        ]
        cutoffs[market] = days[0] if days else None
        eligibility = (
            _eligibility(db, spec, symbols, days[0])
            if days
            else dict.fromkeys(symbols, True)
        )
        symbols = [s for s in symbols if eligibility[s] is True]
        series = defaultdict(dict)
        estimated = defaultdict(list)
        dates = defaultdict(dict)
        if days and symbols:
            for dataset, keys in datasets.items():
                loaded = (
                    _derived(db, dataset, keys, symbols, days)
                    if spec.universe and dataset in ("技术指标", "筹码分布")
                    else _load(db, dataset, keys, symbols, days)
                )
                for symbol, key, values, stamp in loaded:
                    series[symbol][key] = values
                    if values[0] is not None:
                        dates[symbol][key] = stamp
            _fill_caps(db, fields, symbols, days, series, dates, estimated)
        ranks = {}
        for key in {r.field for r in rules if r.op == "top"}:
            valid = sorted(
                [
                    series[s][key][0]
                    for s in symbols
                    if days
                    and series[s]["close"][0] is not None
                    and series[s][key][0] is not None
                ],
                reverse=True,
            )
            ranks[key] = {
                v: (i, len(valid)) for i, v in reversed(list(enumerate(valid, 1)))
            }
        for item in candidates:
            symbol = item["symbol"]
            if eligibility[symbol] is False:
                continue
            data = series[symbol]
            missing = []
            verdict = None
            if eligibility[symbol] is None:
                missing.append("缺少基准日 ST 或停牌状态")
            elif not days or data["close"][0] is None:
                missing.append("缺少市场最新日线" if days else "市场暂无日线")
            else:
                blocks = []
                for group in spec.blocks:
                    checks = []
                    for rule in group.rules:
                        rank = ranks.get(rule.field, {}).get(data[rule.field][0])
                        value = evaluate(rule, data, rank)
                        if value is None:
                            label = " / ".join(
                                METRICS[k].label for k in (rule.field, rule.other) if k
                            )
                            missing.append(label + " 数据或窗口不足")
                        checks.append(value)
                    blocks.append(combine(group.logic, checks))
                verdict = combine(spec.logic, blocks)
            result.append(
                {
                    "symbol": symbol,
                    "name": item["name"] or names.get(symbol, ""),
                    "market": market,
                    "day": cutoffs[market],
                    "status": "missing"
                    if verdict is None
                    else "hit"
                    if verdict
                    else "miss",
                    "missing": list(dict.fromkeys(missing)),
                    "values": {k: v[0] for k, v in data.items()},
                    "dates": dates[symbol],
                    "estimated": sorted(estimated[symbol]),
                }
            )
    return {"rows": result, "fields": fields, "dates": cutoffs}

"""全市场截止日的定向批量查询。只处理冻结代码，同一批内按证券隔离缺数。"""

from datetime import date, datetime
from decimal import Decimal

from ..market.windows import ZONE
from . import feeds
from .catalog import candidates
from .status import suspensions
from .tables import table_name

PROVIDERS = {
    "日线": "eastmoney",
    "资金分档": "eastmoney",
    "估值": "eastmoney",
    "交易状态": "tencent",
}
SIZE = 50
MIN_SCOPE = 100


def groups(parts, source, limit):
    """只合并连续的同市场、同首选来源当日项，保留逐股执行序号。"""
    batches = {}
    i = 0
    while i < limit:
        ds, market, _, symbol = parts[i]
        j = i + 1
        while j < limit and parts[j][:2] == (ds, market):
            j += 1
        if (
            symbol
            and ds in PROVIDERS
            and candidates(source, ds, market)[:1] == [PROVIDERS[ds]]
        ):
            for offset in range(i, j, SIZE):
                members = [p[3] for p in parts[offset : min(offset + SIZE, j)]]
                if len(members) > 1:
                    batches[offset] = members
        i = j
    return batches


def needed(db, ds, symbols, end, recurring):
    """每块只查一次实收和停牌。手动更新保留估值、资金和状态的刷新语义。"""
    if ds == "交易状态" or (not recurring and ds != "日线"):
        return symbols
    scope = set(symbols)
    if recurring:
        scope = {
            r["symbol"]
            for r in db.execute(
                """SELECT symbol FROM a_share a WHERE symbol=ANY(%s)
            AND (list_date IS NULL OR list_date<=%s)
            AND EXISTS (SELECT FROM trade_calendar c WHERE c.market=a.market AND c.business_date=%s AND is_open)""",
                (symbols, end, end),
            )
        }
    table = table_name(ds)
    where = "day=%s AND adjust='none'" if ds == "日线" else "business_date=%s"
    present = {
        r["symbol"]
        for r in db.facts(
            table,
            f'SELECT DISTINCT symbol FROM "{table}" WHERE symbol=ANY(%s) AND {where}',
            (symbols, end),
            symbols=symbols,
            lo=end,
            hi=end,
        )
    }
    halted = suspensions(db, symbols, end, end)
    return [
        s for s in symbols if s in scope and s not in present and (s, end) not in halted
    ]


def _quotes(ds, symbol, row, end):
    stamp = datetime.fromtimestamp(int(row["f124"]), ZONE)
    if stamp.date() != end or stamp.hour < 15:
        return
    base = {"security_id": symbol, "trade_date": str(end)}
    if ds == "日线":
        # fltt=2 返回价格原值、成交量（手）、金额（元）及百分数。
        if any(
            row[k] in (None, "", "-", "--")
            for k in ("f2", "f3", "f4", "f5", "f6", "f7", "f8", "f15", "f16", "f17")
        ):
            return
        lots = Decimal(str(row["f5"]))
        if lots <= 0 or Decimal(str(row["f6"])) <= 0:
            return
        yield {
            **base,
            "adjust": "none",
            "open": row["f17"],
            "high": row["f15"],
            "low": row["f16"],
            "close": row["f2"],
            "raw_volume": str(lots),
            "volume_unit": "lot_100",
            "volume": str(lots * 100),
            "amount": row["f6"],
            "amplitude": feeds.ratio(row["f7"]),
            "change_pct": feeds.ratio(row["f3"]),
            "change": row["f4"],
            "turnover": feeds.ratio(row["f8"]),
        }
    else:
        buckets = [
            ("主力", 62, 184),
            ("小单", 84, 87),
            ("中单", 78, 81),
            ("大单", 72, 75),
            ("超大单", 66, 69),
        ]
        if any(
            row[f"f{i}"] in (None, "", "-", "--") for _, a, b in buckets for i in (a, b)
        ):
            return
        for name, amount, ratio in buckets:
            yield {
                **base,
                "bucket": name,
                "net": row[f"f{amount}"],
                "net_ratio": feeds.ratio(row[f"f{ratio}"]),
            }


def extract(q, call):
    """单请求只发送目标代码。跨市场、重复代码拒绝整批，缺字段和非收盘行留给原入口。"""
    if q.provider == "tencent":
        yield from feeds.tencent(
            call, q.dataset, q.market, list(q.symbols), q.start, q.end, {}
        )
        return
    codes = {s.split(".")[1]: s for s in q.symbols}
    exchange = 1 if q.market == "SH" else 0
    valuation = q.dataset == "估值"
    if valuation:
        values = ",".join(f'"{code}"' for code in codes)
        result = call(
            "https://datacenter-web.eastmoney.com/api/data/v1/get",
            params={
                "reportName": "RPT_VALUEANALYSIS_DET",
                "columns": "ALL",
                "filter": f"(SECURITY_CODE in ({values}))(TRADE_DATE='{q.end}')",
                "pageNumber": 1,
                "pageSize": SIZE,
                "source": "WEB",
                "client": "WEB",
            },
        ).json()["result"]
        rows = result["data"]
    else:
        fields = (
            "f2,f3,f4,f5,f6,f7,f8,f15,f16,f17"
            if q.dataset == "日线"
            else "f62,f184,f66,f69,f72,f75,f78,f81,f84,f87"
        )
        rows = call(
            "https://push2.eastmoney.com/api/qt/ulist.np/get",
            params={
                "secids": ",".join(f"{exchange}.{code}" for code in codes),
                "fields": "f12,f13,f124," + fields,
                "fltt": 2,
                "invt": 2,
            },
        ).json()["data"]["diff"]
    for row in rows:
        code = row["SECURITY_CODE" if valuation else "f12"]
        if code not in codes or (not valuation and str(row["f13"]) != str(exchange)):
            raise ValueError("identity")
        symbol = codes.pop(code)
        if valuation:
            if row.get("SECUCODE", f"{code}.{q.market}") != f"{code}.{q.market}":
                raise ValueError("identity")
            if row.get("TOTAL_MARKET_CAP") and feeds.day(row["TRADE_DATE"]) == str(
                q.end
            ):
                yield {
                    "security_id": symbol,
                    "trade_date": str(q.end),
                    "basis": "TTM/MRQ",
                    "pe": row.get("PE_TTM"),
                    "pb": row.get("PB_MRQ"),
                    "ps": row.get("PS_TTM"),
                    "pcf_ttm": row.get("PCF_OCF_TTM"),
                    "market_cap": row["TOTAL_MARKET_CAP"],
                }
        else:
            try:
                records = list(_quotes(q.dataset, symbol, row, q.end))
            except (ArithmeticError, KeyError, ValueError, TypeError, OSError):
                continue
            yield from records


def covered_history(db, ds, symbols, start, end, *, incremental=False, calendar=None, cutoff_only=None):
    """批查完整覆盖的证券，并将仅缺截止日的证券加入 cutoff_only。"""
    market = symbols[0][:2]
    trading = {
        r["business_date"]
        for r in db.execute(
            """SELECT business_date FROM trade_calendar WHERE market=%s
           AND business_date BETWEEN %s AND %s AND is_open""",
            (market, start, end),
        )
    }
    if calendar:
        trading.update(day for day, opened in calendar.items() if opened and start <= day <= end)
    if not trading:
        return set(symbols)
    from .. import stock_tracking
    limits = stock_tracking.bounds(db,ds,symbols)
    covered = set()
    for r in db.execute("SELECT symbol,list_date FROM a_share WHERE symbol=ANY(%s)",(symbols,)):
        sym = r["symbol"]
        lo = max(start,r["list_date"] or start)
        span = limits.get(sym)
        missing = {d for d in trading if d>=lo and (not span or d>span[1] or (not incremental and d<span[0]))}
        if not missing:
            covered.add(sym)
        elif cutoff_only is not None and missing == {end}:
            cutoff_only.add(sym)
    return covered


def covered_status(db, symbols, source, start, end, initialize):
    """历史任务只检查确认边界，当日任务核对指定来源的快照。"""
    if source != "baostock" or not initialize:
        return {
            row["symbol"]
            for row in db.facts(
                "security_status",
                """SELECT DISTINCT symbol FROM security_status WHERE symbol=ANY(?)
                   AND business_date=? AND provider=? AND suspended IS NOT NULL""",
                (symbols, end, source),
                symbols=symbols,
                lo=end,
                hi=end,
            )
        }
    # 对初始化，扩大回溯范围后不能仅凭最新一日跳过。历史请求也不能用腾讯快照作证明。
    covered = {
        r["symbol"]: r["first"]
        for r in db.execute(
            """SELECT a.symbol,greatest(%s,a.list_date) AS first FROM a_share a
           JOIN collection_cursor c ON c.symbol=a.symbol AND c.market=a.market
           WHERE a.symbol=ANY(%s) AND c.dataset='交易状态:baostock'
             AND c.checked_from<=greatest(%s,a.list_date) AND c.checked_until>=%s""",
            (start, symbols, start, end),
        )
    }
    return set(covered)


def block_end(parts, index, limit, *, size=None):
    """同阶段连续执行项的右开边界，与定向批次按相同长度切分。"""
    stop = index + 1
    while stop < min(limit, index + (size or SIZE)) and parts[stop][:2] == parts[index][:2]:
        stop += 1
    return stop


def eligibility(cfg, symbols, day, fetch, current):
    """批量补充未登记的上市边界。缺行、未知状态、其他日期均不能证明停牌。"""
    with cfg.db() as db:
        listings = {
            r["symbol"]: (r["list_date"], r["delist_date"])
            for r in db.execute(
                """SELECT DISTINCT ON (symbol) symbol,list_date,delist_date FROM security_master
                WHERE symbol=ANY(%s) AND business_date<=%s
                ORDER BY symbol,business_date DESC,updated_at DESC,id DESC""",
                (symbols, day),
            )
        }
        missing = {s for s in symbols if not listings.get(s, (None,))[0]}
        halted = {s for s, _ in suspensions(db, symbols, day, day)} if current else set()
    mainland = {s for s in symbols if s.startswith(("SH.", "SZ."))}
    if len(mainland) >= MIN_SCOPE:
        if missing & mainland:
            for row in fetch("证券"):
                symbol = row["security_id"]
                if symbol in missing and symbol in mainland:
                    lo, hi = row["list_date"], row["delist_date"]
                    listings[symbol] = (
                        date.fromisoformat(lo) if lo else None,
                        listings.get(symbol, (None, None))[1] or (date.fromisoformat(hi) if hi else None),
                    )
        if current:
            for row in fetch("交易状态"):
                if (row["security_id"] in mainland and row["trade_date"] == day.isoformat()
                        and row["suspended"] is True):
                    halted.add(row["security_id"])
    reasons = dict.fromkeys(halted, "suspended")
    for symbol, (lo, hi) in listings.items():
        if hi and day >= hi:
            reasons[symbol] = "delisted"
        elif lo and day < lo:
            reasons[symbol] = "not_listed"
    return listings, reasons

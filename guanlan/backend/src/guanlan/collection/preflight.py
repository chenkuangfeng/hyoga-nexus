"""按执行批次预检覆盖。只裁剪可证明不需要执行的项，其他项保留原有的来源、窗口和修订检查。"""


from .. import stock_tracking
from ..research import sources
from . import ths_boards
from .catalog import DERIVED, candidates
from .chips import VERSION
from .cursors import POLICY
from .tables import strategy_of

# 以下数据集的水位不等价于实收覆盖，必须由行情、交易日历或来源专用逻辑确认。
FACT_CHECK = {
    "日线",
    "交易状态",
    "估值",
    "资金分档",
    "复权因子",
    "指数",
    "分钟",
    "港股分钟",
    "逐笔成交",
}


def policy(dataset: str) -> str:
    """所有数据集沿用注册策略；不可回放和有专用校验的项目不使用通用水位捷径。"""
    strategy = strategy_of(dataset)
    if POLICY[dataset] in ("master", "whole", "cycle", "period", "live"):
        return "specialized"
    if dataset in DERIVED:
        return "derived"
    if dataset in ("同花顺行业日线", "同花顺概念日线"):
        return "board"
    if dataset not in FACT_CHECK and strategy == "range":
        return "interval"
    return "specialized"


def _covered_chips(db, symbols, start, end):
    """输入未修订时仍核对算法版本和每个有换手的交易日，扩档和缺行回到原计算流程。"""
    for offset in range(0, len(symbols), 16):
        group = symbols[offset : offset + 16]
        present = db.facts(
            "chip_daily",
            """
            SELECT symbol,business_date FROM chip_daily WHERE symbol=ANY(?)
            AND business_date BETWEEN ? AND ? AND json_extract_string(extra,'$.algorithm')=?""",
            (group, start, end, VERSION),
            symbols=group,
            lo=start,
            hi=end,
        )
        prior = [(r["symbol"], r["business_date"]) for r in present]
        if not prior:
            continue
        names, days = zip(*prior, strict=True)
        missing = db.facts(
            "daily_bar",
            """
            WITH prior AS (SELECT unnest(?::VARCHAR[]) AS symbol,unnest(?::DATE[]) AS day)
            SELECT DISTINCT symbol FROM daily_bar ANTI JOIN prior USING(symbol,day)
            WHERE symbol=ANY(?) AND adjust='none' AND day BETWEEN ? AND ? AND turnover::DOUBLE>0""",
            (list(names), list(days), group, start, end),
            symbols=group,
            lo=start,
            hi=end,
        )
        yield from set(names).difference(r["symbol"] for r in missing)


def _derived(db, dataset, symbols, start, end):
    """空清单无需打开 DuckDB。历史修订、版本切换或新增开市日交回原计算入口。"""
    rows = db.execute(
        """
        WITH requested AS (SELECT unnest(%s::text[]) AS symbol),
        files AS (
            SELECT symbol, max(latest) FILTER (WHERE dataset='daily_bar') AS last_bar,
                   max(latest) AS last_input, max(modified) FILTER (WHERE dataset<>'chip_daily') AS modified,
                   bool_or(dataset='chip_daily') AS has_chip
            FROM parquet_file WHERE dataset=ANY(%s) AND period<=%s AND symbol=ANY(%s)
            GROUP BY symbol
        ), calendar AS (
            SELECT market,max(business_date) FILTER (WHERE is_open) AS opened,
                   max(updated_at) AS modified
            FROM trade_calendar WHERE business_date<=%s GROUP BY market
        )
        SELECT r.symbol,f.last_bar, f.has_chip,
               (f.modified<u.last_synced_at AND (c.modified IS NULL OR c.modified<u.last_synced_at)) AS stable,
               (p.day<=%s AND f.last_input<=p.day AND f.modified<p.checked_at
                AND (c.opened IS NULL OR c.opened<=p.day)
                AND (c.modified IS NULL OR c.modified<p.checked_at)) AS unchanged
        FROM requested r LEFT JOIN files f USING(symbol)
        LEFT JOIN calendar c ON c.market=split_part(r.symbol,'.',1)
        LEFT JOIN collection_cursor u ON u.symbol=r.symbol AND u.market=split_part(r.symbol,'.',1)
            AND u.dataset='筹码分布'
        LEFT JOIN score_progress p ON p.symbol=r.symbol AND p.version=(
            SELECT version FROM score_rule WHERE active)
        """,
        (
            symbols,
            ["daily_bar", "security_status"]
            + (["chip_daily"] if dataset == "筹码分布" else []),
            end,
            symbols,
            end,
            end,
        ),
    )
    skipped = {}
    stable = []
    for row in rows:
        if not row["last_bar"] and not row["has_chip"]:
            skipped[row["symbol"]] = "missing_daily"
        elif dataset == "技术指标" and row["unchanged"]:
            skipped[row["symbol"]] = "no_new_bars"
        elif (
            dataset == "筹码分布"
            and row["stable"]
            and row["has_chip"]
            and row["last_bar"]
        ):
            stable.append(row["symbol"])
    skipped.update(dict.fromkeys(_covered_chips(db, stable, start, end), "covered"))
    return skipped


def _boards(db, dataset, market, names, start, end):
    """按板块的确认边界展开待请求年份，交易日历仅用于排除休市日。"""
    rows = db.execute(
        """SELECT symbol,checked_from,checked_until FROM collection_cursor
        WHERE dataset=%s AND market=%s AND symbol=ANY(%s)""", (dataset,market,names)
    )
    observed = {r["symbol"]: {r["checked_from"],r["checked_until"]} for r in rows
                if r["checked_from"] and r["checked_until"]}
    calendar = {r["business_date"]: False for r in db.execute(
        """SELECT business_date FROM trade_calendar
           WHERE market=%s AND business_date BETWEEN %s AND %s AND NOT is_open""",
        (market,start,end),
    )}
    return {name: ths_boards.missing_years(start,end,observed.get(name,set()),calendar)
            for name in names}


class Preflight:
    """在首次进入每个连续分片时读取最新已提交的数据，避免派生项读到日线采集之前的状态。"""

    def __init__(self, parts, boards):
        self.parts = parts
        self.boards = boards
        self.until = 0
        self.skips = {}
        self.years = {}

    def check(self, cfg, task, index, start, end, source, guard, progress):
        """返回可跳过原因或 None。每批保持原序号，强刷和指定修订窗口由调用方排除。"""
        ds, market, _, symbol = self.parts[index]
        kind = policy(ds)
        if kind == "specialized" or source == "csv":
            return None
        if kind == "interval" and (
            not symbol or task.get("window_mode") not in ("history", "incremental")
        ):
            return None
        if kind == "board" and index not in self.boards:
            return None
        if index >= self.until:
            limit = 64 if kind == "board" else 512
            self.until = index
            keys = []
            while self.until < min(len(self.parts), index + limit):
                part = self.parts[self.until]
                if part[:2] != (ds, market):
                    break
                keys.append(self.boards.get(self.until, part[3]))
                self.until += 1
            self.skips = {}
            self.years = {}
            with cfg.db() as db:
                guard(db, task, progress)
                if kind == "derived":
                    if ds == "筹码分布":
                        if not sources.allowed(db, "local", ds):
                            return None
                        # 已有筹码时还需读取历史文件，缩短持锁时间。空库仍走大批预检。
                        if (
                            len(keys) > 32
                            and db.execute(
                                "SELECT 1 FROM parquet_file WHERE dataset='chip_daily' AND symbol=ANY(%s) LIMIT 1",
                                (keys,),
                            ).fetchone()
                        ):
                            keys = keys[:32]
                            self.until = index + len(keys)
                    self.skips = _derived(db, ds, keys, start, end)
                elif kind == "board" and sources.allowed(db, "ths", ds):
                    self.years = _boards(db, ds, market, keys, start, end)
                    self.skips = {
                        name: "covered"
                        for name, years in self.years.items()
                        if not years
                    }
                elif (
                    kind == "interval"
                    and start <= end
                    and any(
                        sources.allowed(db, p, ds)
                        for p in candidates(source, ds, market)
                    )
                ):
                    if all(stock_tracking.STOCK.fullmatch(s) for s in keys):
                        self.skips = {s: "covered" for s,(lo,hi) in stock_tracking.bounds(db,ds,keys).items()
                                      if lo <= start and hi >= end}
                        return self.skips.get(symbol)
                    # 只核对首尾，内部空洞由质量监控识别。
                    self.skips = {
                        r["symbol"]: "covered"
                        for r in db.execute(
                            """SELECT symbol FROM collection_cursor
                           WHERE dataset=%s AND market=%s AND symbol=ANY(%s)
                           AND checked_from<=%s AND checked_until>=%s""",
                            (ds, market, keys, start, end),
                        )
                    }
        return self.skips.get(self.boards.get(index, symbol))

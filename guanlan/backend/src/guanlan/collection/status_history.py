"""全市场历史交易状态写入。按证券限制 DuckDB 同时打开的文件，按日期合并同一年度分区的写入。"""

from collections import defaultdict

import duckdb

MAX_SYMBOLS = 32
MAX_DAYS = 20
MAX_ROWS = 60000


def commit_rows(cfg, task, progress, pending, outcomes, *, guard, store, advance):
    """分片提交状态和真实日期水位。内存不足时回滚并缩小分片，绝不重放已提交部分。"""

    def write(market, symbols):
        rows = [row for symbol in symbols for _, row in pending[symbol]]
        dates = defaultdict(list)
        for symbol in symbols:
            for day, _ in pending[symbol]:
                dates[day].append(symbol)
        changes = {}
        try:
            with cfg.db() as db:
                guard(db, task, progress)
                store(db, task, "交易状态", market, "baostock", rows, changes=changes)
                for day, members in dates.items():
                    advance(db, "交易状态:baostock", market, members, day, day)
                guard(db, task, progress)
        except duckdb.OutOfMemoryException:
            if len(symbols) == 1:
                raise
            mid = len(symbols) // 2
            write(market, symbols[:mid])
            write(market, symbols[mid:])
            return
        for symbol in symbols:
            outcomes[symbol]["received"] += len(pending.pop(symbol))
            outcomes[symbol]["written"] += changes.get(symbol, 0)

    for market in ("SH", "SZ"):
        symbols = sorted(s for s in pending if s.startswith(market + "."))
        for offset in range(0, len(symbols), MAX_SYMBOLS):
            write(market, symbols[offset : offset + MAX_SYMBOLS])

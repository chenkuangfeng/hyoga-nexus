"""全市场历史交易状态写入。按证券限制 DuckDB 同时打开的文件，按日期合并同一年度分区的写入。"""

from contextlib import contextmanager
from threading import Event, Thread
from time import monotonic

import duckdb
import psycopg

from ..status_files import MAX_SYMBOLS

RENEW_SECONDS = 8
STALL_SECONDS = 180
LIVE_FIELDS = (
    "batch_size",
    "batch_done",
    "status_day",
    "days_done",
    "days_total",
    "status_written",
)
MAX_DAYS = 20
MAX_ROWS = 60000


@contextmanager
def renew_while_writing(cfg, task):
    """独立短事务续租，不覆盖进度。取消、过期或更换代次即停止，最终提交仍须通过原授权检查。"""
    stop = Event()
    last_commit = monotonic()

    def committed():
        nonlocal last_commit
        last_commit = monotonic()

    def renew():
        while not stop.wait(RENEW_SECONDS):
            # 挂死的写入不能无限续租，未提交时交回原有的超时恢复流程。
            if monotonic() - last_commit >= STALL_SECONDS:
                return
            try:
                with cfg.db() as db:
                    db.execute("SET LOCAL lock_timeout='1s'")
                    if not db.execute(
                        """UPDATE job SET lease_until=clock_timestamp()+interval '30 seconds'
                        WHERE id=%s AND generation=%s AND state='running'
                        AND lease_until>clock_timestamp()""",
                        (task["id"], task["generation"]),
                    ).rowcount:
                        return
            except psycopg.Error:
                # 短暂锁竞争交给下一次续租，绝不抢回已过期任务。
                continue

    worker = Thread(target=renew, name="status-lease", daemon=True)
    worker.start()
    try:
        yield committed
    finally:
        stop.set()
        worker.join()


def _advance_received(db, market, symbols, pending):
    """按实际收齐的证券日期聚合区间。每片只更新一次水位，保留休市和缺报形成的空洞。"""
    pairs = [(symbol, day) for symbol in symbols for day, _ in pending[symbol]]
    db.execute(
        """
        INSERT INTO sync_cursor(dataset,market,symbol,earliest_date,latest_date,last_synced_at,covered_dates)
        SELECT '交易状态:baostock',%s,symbol,min(day),max(day),clock_timestamp(),
               range_agg(daterange(day,day,'[]'))
        FROM unnest(%s::text[],%s::date[]) AS d(symbol,day)
        GROUP BY symbol ORDER BY symbol
        ON CONFLICT(dataset,market,symbol) DO UPDATE SET
            covered_dates=coalesce(sync_cursor.covered_dates,
                CASE WHEN sync_cursor.earliest_date IS NOT NULL AND sync_cursor.latest_date IS NOT NULL
                    THEN datemultirange(daterange(sync_cursor.earliest_date,sync_cursor.latest_date,'[]'))
                    ELSE '{}'::datemultirange END) + excluded.covered_dates,
            earliest_date=least(sync_cursor.earliest_date,excluded.earliest_date),
            latest_date=greatest(sync_cursor.latest_date,excluded.latest_date),
            last_synced_at=clock_timestamp()""",
        (market, [s for s, _ in pairs], [d for _, d in pairs]),
    )


def commit_rows(cfg, task, progress, pending, outcomes, *, guard, store, ready):
    """分片提交状态和真实日期水位。内存不足时回滚并缩小分片，绝不重放已提交部分。"""

    tracker = task["dataset_tracker"]
    row = tracker.row
    row.update(batch_size=len(pending), batch_done=0)
    tracker.next_update = 0
    with cfg.db() as db:
        guard(db, task, progress)

    def write(market, symbols):
        rows = [record for symbol in symbols for _, record in pending[symbol]]
        changes = {}

        def check(db):
            # 发布进度与清单共享提交点。外层逐股结算前单独累计，避免写入行数重复相加。
            row["batch_done"] += len(symbols)
            row["status_written"] = row.get("status_written", 0) + sum(changes.values())
            if row["batch_done"] == row["batch_size"]:
                row["days_done"] += ready
            tracker.next_update = 0
            guard(db, task, progress)

        try:
            with cfg.db() as db:
                db.guard_publication(check)
                store(db, task, "交易状态", market, "baostock", rows, changes=changes)
                _advance_received(db, market, symbols, pending)
        except duckdb.OutOfMemoryException:
            if len(symbols) == 1:
                raise
            mid = len(symbols) // 2
            write(market, symbols[:mid])
            write(market, symbols[mid:])
            return
        committed()
        for symbol in symbols:
            outcomes[symbol]["received"] += len(pending.pop(symbol))
            outcomes[symbol]["written"] += changes.get(symbol, 0)

    with renew_while_writing(cfg, task) as committed:
        for market in ("SH", "SZ"):
            symbols = sorted(s for s in pending if s.startswith(market + "."))
            for offset in range(0, len(symbols), MAX_SYMBOLS):
                write(market, symbols[offset : offset + MAX_SYMBOLS])

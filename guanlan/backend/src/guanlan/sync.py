"""行情与交易中的腾讯日线。网络请求期间不占用事务，提交前重新核对资格。"""

from datetime import datetime

from psycopg import Connection
from psycopg.types.json import Jsonb

from . import market
from .market.pacing import cooldown
from .market.providers.bse import history_start


def heartbeat(db: Connection, task: dict, progress: int) -> bool:
    tracker = task.get("dataset_tracker")
    snapshot = tracker.snapshot(task.get("vendor")) if tracker else None
    return bool(
        db.execute(
            """UPDATE job SET progress=%s,dataset_progress=COALESCE(%s,dataset_progress),lease_until=clock_timestamp()+interval '30 seconds'
      WHERE id=%s AND state='running' AND generation=%s AND lease_until>clock_timestamp()""",
            (progress, Jsonb(snapshot) if snapshot is not None else None, task["id"], task["generation"]),
        ).rowcount
    )


def collect(settings, task, client, symbol, result, check, authorize):
    """腾讯按页增量采集，分组执行器负责租约、范围复核、限速和最终状态。"""
    to = datetime.fromisoformat(task["payload"]["daily_end"]).date()

    def cool_down(vendor, seconds):
        with settings.db() as db:
            cooldown(db, vendor, seconds)

    with settings.db() as db:
        check(db)
        blocked = {
            r["vendor"]
            for r in db.execute(
                "SELECT vendor FROM source_cooldown WHERE retry_at > now()"
            )
        }
        bounds = (
            db.execute(
                """SELECT requested_from FROM sync_cursor
                   WHERE dataset='日线' AND market=%s AND symbol=%s""", (symbol.split(".")[0], symbol)
            ).fetchone()
            or {}
        )
        if bounds:
            bounds.update(
                db.facts(
                    "daily_bar",
                    "SELECT max(day) AS latest FROM daily_bar WHERE symbol=?",
                    (symbol,),
                    symbols={symbol},
                ).fetchone()
            )
    router = market.DailyRouter(
        requests_per_minute=task["payload"]["rate"], blocked=blocked, on_limit=cool_down
    )
    start = history_start(symbol, market.start_date(to, result["years"]))
    repair = task["payload"].get("repair")
    intervals = market.windows(start, to, bounds.get("requested_from"), bounds.get("latest"))
    if "daily_ranges" in task:
        # 单股首次采集缺少日历时可能给出完整历史区间，腾讯每页最多 640 行。
        intervals = (
            page for lo, hi in task["daily_ranges"]
            for page in market.windows(lo, hi, None, None)
        )
    if repair:
        day = datetime.fromisoformat(repair["day"]).date()
        intervals = [(day, day)]
    # 只有整股所有分页都成功后才可跳过该股，中途退出由日线已有水位续接。
    intervals = list(intervals)
    empty_window = False
    for index, (lo, hi) in enumerate(intervals):
        try:
            page = router.fetch(client, symbol, lo, hi, authorize, result["attempts"])
        except market.SourceError as exc:
            # 两个入口均无可用记录时，其他日期仍可独立入库。不能把缺页当作完成。
            if (str(exc) != "no_data" or task.get("schedule_code") != "universe"
                    or not task["payload"].get("initialize")):
                raise
            empty_window = True
            continue
        with settings.db() as db:
            check(db)
            result["written"] += market.save(db, task["id"], symbol, None if repair else lo, page)
            result["received"] += len(page.rows)
            if not empty_window and task.get("resume_key") and index == len(intervals) - 1 and result["received"]:
                from .collection import checkpoint
                checkpoint.save(db, task, "tencent", symbol)
    if empty_window:
        raise market.SourceError("no_data")

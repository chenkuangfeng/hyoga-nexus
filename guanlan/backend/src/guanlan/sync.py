"""行情与交易中的腾讯日线。网络请求期间不占用事务，提交前重新核对资格。"""

from datetime import datetime

from psycopg import Connection
from psycopg.types.json import Jsonb

from . import market
from .market.pacing import cooldown
from .market.providers.bse import history_start


def heartbeat(db: Connection, task: dict, progress: int) -> bool:
    tracker = task.get("dataset_tracker")
    if tracker:
        progress = tracker.visible_progress(progress)
    snapshot = tracker.snapshot(task.get("vendor")) if tracker else None
    return bool(
        db.execute(
            """UPDATE job SET progress=%s,completed_units=greatest(completed_units,%s),
            dataset_progress=COALESCE(%s,dataset_progress),lease_until=clock_timestamp()+interval '30 seconds'
      WHERE id=%s AND state='running' AND generation=%s AND lease_until>clock_timestamp()""",
            (max(progress, task.get("resume_floor") or 0), tracker.checkpoint if tracker else 0, Jsonb(snapshot) if snapshot is not None else None, task["id"], task["generation"]),
        ).rowcount
    )


def collect(settings, task, client, symbol, result, check, authorize):
    """腾讯按页增量采集，采集引擎负责租约、范围复核、限速和最终状态。"""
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
        bounds = db.execute(
            """SELECT least(checked_from,requested_from) AS first,checked_until AS last
               FROM collection_cursor WHERE dataset='日线' AND market=%s AND symbol=%s""",
            (symbol.split(".")[0], symbol)
        ).fetchone() or {}
    router = market.DailyRouter(
        # authorize 在每页和备用入口前按数据库时隙限速，不能再固定等待一次。
        requests_per_minute=task["payload"]["rate"], blocked=blocked, on_limit=cool_down,
        externally_paced=True,
    )
    start = history_start(symbol, market.start_date(to, result["years"]))
    repair = task["payload"].get("repair")
    if task["payload"].get("force"):
        bounds = {}
    revision = task["payload"].get("revisions", {}).get("日线", 0)
    intervals = market.windows(start, to, bounds.get("first"), bounds.get("last"), revision=revision)
    if "daily_ranges" in task:
        intervals = (
            page for lo, hi in task["daily_ranges"]
            for page in market.windows(lo, hi, None, None)
        )
    if repair:
        day = datetime.fromisoformat(repair["day"]).date()
        intervals = [(day, day)]
    empty_window = False
    attempted = False
    for lo, hi in intervals:
        attempted = True
        try:
            page = router.fetch(client, symbol, lo, hi, authorize, result["attempts"])
        except market.SourceError as exc:
            # 两个入口均无可用记录时，其他日期仍可独立入库。不能把缺页当作完成。
            if (str(exc) != "no_data" or not task["payload"]["selection"].get("exchanges")
                    or not task["payload"].get("initialize")):
                raise
            # 连续两页无实收时保留剩余区间给其他来源。
            if empty_window and not result["received"] and "daily_first" in task["payload"]:
                raise
            empty_window = True
            continue
        with settings.db() as db:
            check(db)
            result["written"] += market.save(db, task["id"], symbol, None if repair else lo, page)
            if not repair and page.rows:
                from .collection.cursors import advance
                advance(db, "日线", symbol[:2], [symbol], lo, hi)
            result["received"] += len(page.rows)
    if not attempted:
        result["skipped"] = "covered"
    if empty_window:
        raise market.SourceError("no_data")

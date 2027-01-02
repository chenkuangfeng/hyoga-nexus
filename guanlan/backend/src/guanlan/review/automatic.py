"""本地收盘复盘消费队列。由独立复盘轮询触发，不提交联网任务。"""

from datetime import datetime

from ..config import Settings
from ..market.windows import ZONE, cutoff
from .api import Scope, publish


def after_close(cfg: Settings, now: datetime | None = None):
    """每次至多处理四份。生成时新到的修订由时间戳保护，失败时保留待办。"""
    with cfg.db() as db:
        if not db.execute(
            "SELECT pg_try_advisory_xact_lock(7021,'review_pending'::regclass::int) AS ok"
        ).fetchone()["ok"]:
            return
        pending = db.execute(
            """SELECT market,day,updated_at FROM review_pending WHERE day<=%s
            ORDER BY day DESC,market LIMIT 4""",
            (cutoff(now or datetime.now(ZONE)),),
        ).fetchall()
        for row in pending:
            publish(db, Scope(market=row["market"], day=row["day"]))
            db.execute(
                "DELETE FROM review_pending WHERE market=%s AND day=%s AND updated_at=%s",
                (row["market"], row["day"], row["updated_at"]),
            )

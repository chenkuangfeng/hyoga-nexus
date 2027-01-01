"""历史分片慢写续租，仅延长当前代次，提交时由业务方复核计划与用户授权。"""

from contextlib import contextmanager
from threading import Event, Thread
from time import monotonic

import psycopg

RENEW_SECONDS = 8
STALL_SECONDS = 180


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

    worker = Thread(target=renew, name="collection-write-lease", daemon=True)
    worker.start()
    try:
        yield committed
    finally:
        stop.set()
        worker.join()

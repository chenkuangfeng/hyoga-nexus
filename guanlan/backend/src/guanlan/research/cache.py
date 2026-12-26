"""短期窗口缓存独立于长期事实和证据。只清理到期且没有冻结引用的条目。"""

from psycopg import Connection


def publish(db: Connection, task: dict) -> None:
    """仅完整成功的请求可以命中窗口缓存；失败、取消或租约失效不写。"""
    p = task["payload"]
    db.execute(
        """INSERT INTO research_cache(job_id,target,lo,hi,expires_at)
        VALUES(%s,%s,%s,%s,clock_timestamp()+interval '7 days') ON CONFLICT DO NOTHING""",
        (task["id"], p["research"]["key"], p["start"], p["end"]),
    )


def protect(db: Connection, snapshot_id: int, evidence: list[int]) -> None:
    """把已冻结事实的输入作业关联到快照。证据本体由长期修订表保存。"""
    db.execute(
        """INSERT INTO research_reference(snapshot_id,job_id)
           SELECT DISTINCT %s,c.job_id FROM research_revision r
           JOIN research_cache c ON c.job_id=(r.body->>'job_id')::bigint
           WHERE r.id=ANY(%s::bigint[]) ON CONFLICT DO NOTHING""",
        (snapshot_id, evidence),
    )


def summary(db: Connection) -> dict:
    """按物理记录大小估算可回收窗口，排除业务表和固定证据。"""
    return db.execute("""SELECT count(*) AS entries,
          count(*) FILTER (WHERE pinned) AS protected,
          coalesce(sum(bytes) FILTER (WHERE NOT pinned AND expired),0)::bigint AS reclaimable
        FROM (SELECT pg_column_size(c) AS bytes,c.expires_at<=now() AS expired,
             EXISTS(SELECT 1 FROM research_reference ref WHERE ref.job_id=c.job_id) AS pinned
             FROM research_cache c) info""").fetchone()


def prune(db: Connection) -> int:
    """跳过锁定行，不触碰长期事实、作业、证据与授权历史。"""
    return db.execute("""DELETE FROM research_cache WHERE job_id IN (
             SELECT job_id FROM research_cache c WHERE c.expires_at<=now()
               AND NOT EXISTS(SELECT 1 FROM research_reference ref WHERE ref.job_id=c.job_id)
             ORDER BY expires_at LIMIT 500 FOR UPDATE SKIP LOCKED)""").rowcount

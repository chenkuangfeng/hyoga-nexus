"""工作台失败记录清理。列表和删除共用资格判断，不级联删除模型和外部请求。"""

from fastapi import HTTPException
from psycopg import Connection

from ..service import audit

KINDS = {"market", "personal", "factor", "study", "diagnostic", "mine", "monitor"}


def mark_deletable(db: Connection, rows: list[dict]) -> list[dict]:
    """只为失败候选批量核对依赖。零组完成的批次也可能以 done 结束。"""
    candidates = []
    for row in rows:
        kind = row["request"].get("params", {}).get("kind")
        empty = (
            kind == "market" and row["state"] == "done" and row.get("completed") == 0
        )
        if kind in KINDS and (row["state"] == "error" or empty):
            candidates.append(row["id"])
    if candidates:
        blocked = {
            r["id"]
            for r in db.execute(
                """SELECT id FROM quant_model WHERE id=ANY(%s)
                UNION SELECT job FROM quant_agent_job WHERE job=ANY(%s)
                UNION SELECT (request->>'retry')::bigint FROM quant_experiment
                WHERE request->>'retry'=ANY(%s)""",
                (candidates, candidates, list(map(str, candidates))),
            )
        }
        allowed = set(candidates) - blocked
        for row in rows:
            row["can_delete"] = row["id"] in allowed
    return rows


def delete_failed(db: Connection, job: int) -> dict:
    """先锁定原任务，再读取最新依赖。补训持有共享锁直到写入新任务。"""
    row = db.execute(
        """SELECT id,state,request,result->'completed' completed FROM quant_experiment
        WHERE id=%s FOR UPDATE""",
        (job,),
    ).fetchone()
    if not row:
        raise HTTPException(404, "quant_missing")
    if not mark_deletable(db, [row])[0].get("can_delete"):
        raise HTTPException(409, "仅可删除没有关联依赖的失败训练或因子分析记录")
    db.execute("DELETE FROM quant_experiment WHERE id=%s", (job,))
    audit(db, "quant.delete_failed")
    return {"id": job}

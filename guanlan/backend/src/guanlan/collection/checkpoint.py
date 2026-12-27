"""计划中断恢复。完成记录与业务数据同事务提交，正常结束后仅保留长期水位。"""

import hashlib
import json

from .catalog import DERIVED
from .tables import DAILY_LATEST_DATASETS

# 实时项目必须重新观测。本地计算复核原始行情及版本，不以相同日期替代。
LIVE = DAILY_LATEST_DATASETS.union({"分钟", "港股分钟", "盘前分钟", "逐笔成交"}) - {
    "行业成员",
    "概念成员",
}


def _key(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def prepare(db, task: dict) -> dict[str, str]:
    """只读取同一计划、同一截止日和配置的中断记录。调用方已取得当前代次的作业锁。"""
    payload = task["payload"]
    code = task["schedule_code"]
    if payload.get("stock_policies"):
        # 单股任务没有 schedule_code，独立命名空间避免清理同组计划或其他证券的断点。
        code = "stock:" + payload["stock_symbol"]
    task["resume_code"] = code
    scope = _key(
        [
            payload["selection"],
            *([payload["stock_policies"], payload["added_at"]] if "stock_policies" in payload else []),
            payload["end"],
            payload.get("daily_end"),
            payload.get("initialize", False),
            code == "universe" and task["trigger_type"] == "scheduled",
        ]
    )
    task["resume_scope"] = scope
    db.execute(
        "DELETE FROM collection_checkpoint WHERE schedule_code=%s AND scope<>%s",
        (code, scope),
    )
    rows = db.execute(
        """SELECT c.unit_key,c.provider FROM collection_checkpoint c JOIN job j ON j.id=c.job_id
           WHERE c.schedule_code=%s AND c.scope=%s
           AND (j.id=%s OR j.state IN ('cancelled','failed','partial'))""",
        (code, scope, task["id"]),
    )
    return {r["unit_key"]: r["provider"] for r in rows}


def unit(
    task: dict,
    ds: str,
    market: str,
    symbol: str | None,
    members: list | None,
    phase: str | None,
):
    """成员批次按实际名称匹配。全市场有专门实收检查的项目继续核对历史缺口。"""
    if "resume_scope" not in task or ds in DERIVED or ds in LIVE or ds == "日历":
        return None
    if task["schedule_code"] == "universe" and (
        ds in ("日线", "交易状态") or (phase and ds in ("估值", "资金分档"))
    ):
        return None
    return _key([ds, market, symbol, members, phase])


def save(
    db, task: dict, provider: str, symbol: str | None, key: str | None = None
) -> None:
    """调用前已校验数据完整性和计划租约，不为失败或未提交的子项建立断点。"""
    key = key or task.get("resume_key")
    if not key:
        return
    db.execute(
        """INSERT INTO collection_checkpoint(schedule_code,scope,unit_key,symbol,provider,job_id)
           VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (schedule_code,unit_key)
           DO UPDATE SET job_id=excluded.job_id,provider=excluded.provider,scope=excluded.scope""",
        (
            task["resume_code"],
            task["resume_scope"],
            key,
            symbol or "",
            provider,
            task["id"],
        ),
    )


def finish(db, task: dict) -> None:
    """计划正常结束后，下一次运行重新执行正常的增量和修订策略。"""
    if "resume_scope" in task:
        db.execute(
            "DELETE FROM collection_checkpoint WHERE schedule_code=%s",
            (task["resume_code"],),
        )

"""读取授权轨迹。来源类别按 Run 汇总，正文权限在每次读取时复核。"""
from collections import Counter
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_core.platform import Principal
from nexus_platform.errors import NotFound
from nexus_platform.persistence.models import RunTrajectoryRecord
from nexus_platform.persistence.unit_of_work import SqlAlchemyUnitOfWork
from .messages import histories_allowed


def _source_counts(manifest: dict | None) -> dict[str, int]:
    """仅暴露固定分类和数量。插件键、资源标识及内容摘要均不进入返回值。"""
    counts: Counter[str] = Counter()
    for pair in (manifest or {}).get("block_digests") or ():
        if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not isinstance(pair[0], str):
            continue
        category = pair[0].partition(":")[0]
        counts[category if category in {"agent", "channel", "memory", "skills", "knowledge", "session"}
               else "plugin"] += 1
    return dict(counts)


def read_trajectory(session: Session, principal: Principal, tenant_id: UUID, run_id: UUID):
    """在同一事务复核可见性和来源授权，返回轨迹以及执行主体可见的来源分类。"""
    with SqlAlchemyUnitOfWork(session) as work:
        viewer = work.access.require_principal(principal, tenant_id)
        run = work.runs.visible(tenant_id, viewer, run_id)
        if run is None:
            raise NotFound("Run not found")
        owner = run.principal_id == viewer
        authorized = histories_allowed(session, [run], viewer=run)[run.id]
        restricted = not authorized or (not owner and bool((run.context_manifest or {}).get("dependencies")))
        if restricted:
            # 不加载正文，避免修改 ORM 实例或将敏感内容带出事务。
            fields = [column for column in RunTrajectoryRecord.__table__.columns
                      if column.name not in {"request_snapshot", "response_snapshot"}]
            rows = session.execute(select(*fields).where(RunTrajectoryRecord.run_id == run_id)
                                   .order_by(RunTrajectoryRecord.sequence)).mappings()
            return [RunTrajectoryRecord(**row, request_snapshot={}, response_snapshot={}) for row in rows], None
        records = list(session.scalars(select(RunTrajectoryRecord)
                       .where(RunTrajectoryRecord.run_id == run_id).order_by(RunTrajectoryRecord.sequence)))
        return records, _source_counts(run.context_manifest) if owner else None


def list_trajectory_records(session: Session, principal: Principal, tenant_id: UUID, run_id: UUID):
    """兼容仅消费轨迹的既有调用，保留来源权限校验。"""
    return read_trajectory(session, principal, tenant_id, run_id)[0]

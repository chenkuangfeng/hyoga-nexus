"""Transaction-bound event allocation/replay adapter; never commits independently."""
from datetime import datetime
from uuid import UUID
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from nexus_core.platform import new_id
from nexus_platform.persistence.models import RunEventRecord, RunRecord


class SqlAlchemyRunEventRepository:
    """Event allocation under the caller's parent-Run lock; replay never performs execution."""
    def __init__(self, session: Session):
        self.session = session

    def after(self, run_id: UUID, sequence: int, limit: int, *, viewer_id: UUID) -> list[RunEventRecord]:
        """按原序号分页。仅在含来源信息的页复核授权，隐藏字段时仍保留游标。"""
        rows = list(self.session.scalars(select(RunEventRecord).where(
            RunEventRecord.run_id == run_id, RunEventRecord.sequence > sequence)
            .order_by(RunEventRecord.sequence).limit(limit)))
        sensitive = {"memory.used", "context.assembled"}
        if not any(row.event_type in sensitive for row in rows):
            return rows
        from .messages import histories_allowed
        run = self.session.get(RunRecord, run_id)
        if run and run.principal_id == viewer_id and histories_allowed(self.session, [run], viewer=run)[run_id]:
            return rows
        for i, row in enumerate(rows):
            if row.event_type in sensitive:
                rows[i] = RunEventRecord(id=row.id, run_id=row.run_id, sequence=row.sequence,
                    event_type=row.event_type, schema_version=row.schema_version,
                    occurred_at=row.occurred_at, payload={})
        return rows

    def append(self, run_id: UUID, kind: str, payload: dict, at: datetime) -> RunEventRecord:
        """Allocate the next sequence and flush; caller must hold the parent Run lock.

        Flush preserves the existing uniqueness/foreign-key error behavior. This method
        never commits so event, audit and related state updates stay atomic.
        """
        sequence = self.session.scalar(select(func.coalesce(func.max(RunEventRecord.sequence), 0)).where(
            RunEventRecord.run_id == run_id)) + 1
        row = RunEventRecord(id=new_id(), run_id=run_id, sequence=sequence, event_type=kind,
                             schema_version=1, payload=payload, occurred_at=at)
        self.session.add(row)
        self.session.flush()
        # Published to the live bus only once this transaction commits (runs/bus/hook.py).
        from nexus_platform.runs.bus.hook import queue_event
        from nexus_core.run_events import BusEvent
        queue_event(self.session, BusEvent(str(run_id), kind, payload, sequence, at.isoformat() if at else None))
        return row

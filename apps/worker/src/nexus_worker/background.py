"""Unified background scheduler for every durable job outside Run execution.

The scheduler owns admission only. Knowledge, graph, wiki, memory, skill, delivery and maintenance handlers keep
their existing domain state machines and idempotent breakpoints; this module supplies lane concurrency, leases,
heartbeat, retry and cooperative cancellation around them.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from nexus_core.platform import utc_now
from nexus_platform.jobs import ClaimedJob, BackgroundSettings, JobSpec, claim_next, enqueue, finish, heartbeat, is_cancelled, retry
from nexus_platform.persistence.models import (AutomationDeliveryRecord, ChannelDeliveryRecord,
                                               ChannelMessageRecord, CronJobRecord, CronJobRunRecord,
                                               GraphBuildRecord, KnowledgeJobRecord, MemoryCaptureJobRecord,
                                               SessionRecord, SkillVersionRecord, WikiPageRecord, FaqEntryRecord)

logger = logging.getLogger("nexus_worker.background")

BACKOFF_SECONDS = (5, 30, 120, 600)
_PERIODIC_NEXT: dict[str, float] = {}


class RetryLater(Exception):
    """A handler made durable progress but the domain state is not due yet."""

    def __init__(self, delay: float, message: str = "deferred") -> None:
        super().__init__(message)
        self.delay = max(1.0, float(delay))


class PermanentJobFailure(Exception):
    """The handler reached a terminal business failure; do not retry the scheduling row."""


def _aware(value: datetime | None) -> datetime:
    if value is None:
        return utc_now()
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _delay_until(value: datetime | None, default: float) -> float:
    if value is None:
        return default
    return max(1.0, (_aware(value) - utc_now()).total_seconds())


def _spec(*, kind: str, lane: str, tenant_id: UUID | None, run_at: datetime | None = None,
          dedupe: str, payload: dict[str, Any] | None = None, resource_kind: str | None = None,
          resource_id: str | None = None, max_attempts: int = 4, priority: int = 100) -> JobSpec:
    return JobSpec(kind=kind, lane=lane, payload=payload or {}, run_at=_aware(run_at), tenant_id=tenant_id,
                   priority=priority, dedupe_key=dedupe, max_attempts=max_attempts,
                   resource_kind=resource_kind, resource_id=resource_id)


def produce_jobs(factory: sessionmaker[Session], settings: BackgroundSettings) -> int:
    """Reconcile durable domain rows into unified jobs.

    Direct producers enqueue at the normal trigger point. This scan is the crash/upgrade safety net and also covers
    high-frequency external work (deliveries, inbox retries) whose source rows are not creation events in platform
    code. Dedupe keys make a repeated scan harmless.
    """
    now = utc_now()
    created = 0
    with factory() as db, db.begin():
        for job in db.scalars(select(KnowledgeJobRecord).where(
                KnowledgeJobRecord.state == 'pending', KnowledgeJobRecord.available_at <= now)
                .order_by(KnowledgeJobRecord.available_at).limit(100)):
            enqueue(db, _spec(
                kind={"index": "knowledge.index", "cleanup": "knowledge.cleanup", "enrich": "knowledge.enrich",
                      "wiki": "knowledge.wiki.synthesize"}.get(job.kind, f"knowledge.{job.kind}"),
                lane="wiki" if job.kind == "wiki" else "knowledge", tenant_id=job.tenant_id,
                run_at=job.available_at, dedupe=f"knowledge-job:{job.id}",
                payload={"domain_job_id": str(job.id), "kb_id": str(job.kb_id), "domain_kind": job.kind},
                resource_kind="knowledge_job", resource_id=str(job.id), max_attempts=4,
            ))
            created += 1
        for build in db.scalars(select(GraphBuildRecord).where(
                GraphBuildRecord.state.in_(("pending", "running")), GraphBuildRecord.available_at <= now)
                .order_by(GraphBuildRecord.available_at).limit(40)):
            enqueue(db, _spec(
                kind="knowledge.graph.build", lane="graph", tenant_id=build.tenant_id, run_at=build.available_at,
                dedupe=f"graph-build:{build.id}", payload={"build_id": str(build.id), "kb_id": str(build.kb_id)},
                resource_kind="graph_build", resource_id=str(build.id), max_attempts=3,
            ))
            created += 1
        for kb_id in db.scalars(select(WikiPageRecord.kb_id).where(WikiPageRecord.index_state == "pending")
                                .distinct().limit(20)):
            enqueue(db, _spec(kind="knowledge.wiki.index", lane="wiki", tenant_id=_tenant_for_kb(db, kb_id),
                              dedupe=f"wiki-index:{kb_id}", payload={"kb_id": str(kb_id)},
                              resource_kind="knowledge_base", resource_id=str(kb_id)))
            created += 1
        for kb_id in db.scalars(select(FaqEntryRecord.kb_id).where(FaqEntryRecord.index_state == "pending")
                                .distinct().limit(20)):
            enqueue(db, _spec(kind="knowledge.faq.index", lane="wiki", tenant_id=_tenant_for_kb(db, kb_id),
                              dedupe=f"faq-index:{kb_id}", payload={"kb_id": str(kb_id)},
                              resource_kind="knowledge_base", resource_id=str(kb_id)))
            created += 1
        for version in db.scalars(select(SkillVersionRecord).where(
                SkillVersionRecord.build_state == "installing", SkillVersionRecord.build_heartbeat_at.is_(None))
                .order_by(SkillVersionRecord.created_at).limit(10)):
            enqueue(db, _spec(kind="skill.install", lane="maintenance", tenant_id=version.tenant_id,
                              dedupe=f"skill-install:{version.id}", payload={"version_id": str(version.id)},
                              resource_kind="skill_version", resource_id=str(version.id), max_attempts=1))
            created += 1
        for job in db.scalars(select(MemoryCaptureJobRecord).where(
                MemoryCaptureJobRecord.state.in_(("pending", "extracted", "stored")),
                MemoryCaptureJobRecord.available_at <= now,
                or_(MemoryCaptureJobRecord.lease_expires_at.is_(None),
                    MemoryCaptureJobRecord.lease_expires_at <= now)).limit(20)):
            enqueue(db, _spec(kind="memory.capture", lane="memory", tenant_id=job.tenant_id,
                              run_at=job.available_at, dedupe=f"memory-capture:{job.id}",
                              payload={"job_id": str(job.id)}, resource_kind="memory_capture_job",
                              resource_id=str(job.id), max_attempts=4))
            created += 1
        for session_id in db.scalars(select(SessionRecord.id).where(SessionRecord.status == "deleting").limit(10)):
            session = db.get(SessionRecord, session_id)
            enqueue(db, _spec(kind="session.deletion", lane="maintenance", tenant_id=session.tenant_id if session else None,
                              dedupe=f"session-deletion:{session_id}", payload={"session_id": str(session_id)},
                              resource_kind="session", resource_id=str(session_id)))
            created += 1
        if _has_due_schedule(db, now):
            enqueue(db, _spec(kind="automation.schedule", lane="automation", tenant_id=None,
                              dedupe="automation-schedule", payload={}, max_attempts=2))
            created += 1
        if db.scalar(select(AutomationDeliveryRecord.id).where(
                AutomationDeliveryRecord.status == "pending",
                or_(AutomationDeliveryRecord.next_retry_at.is_(None), AutomationDeliveryRecord.next_retry_at <= now))
                .limit(1)) is not None:
            enqueue(db, _spec(kind="delivery.automation", lane="delivery", tenant_id=None,
                              dedupe="automation-delivery", payload={}, max_attempts=2))
            created += 1
        if _channel_work_due(db):
            enqueue(db, _spec(kind="delivery.channel", lane="delivery", tenant_id=None,
                              dedupe="channel-delivery", payload={}, max_attempts=2))
            created += 1
        from nexus_platform.usage.service import unrecorded_runs
        if unrecorded_runs(db, limit=1):
            enqueue(db, _spec(kind="usage.record", lane="maintenance", tenant_id=None,
                              dedupe="usage-record", payload={}))
            created += 1
    created += _produce_periodic(factory, settings)
    return created


def _tenant_for_kb(db: Session, kb_id: UUID) -> UUID | None:
    from nexus_platform.persistence.models import KnowledgeBaseRecord
    return db.scalar(select(KnowledgeBaseRecord.tenant_id).where(KnowledgeBaseRecord.id == kb_id))


def _has_due_schedule(db: Session, now: datetime) -> bool:
    due = db.scalar(select(CronJobRecord.id).where(
        CronJobRecord.state == "active", CronJobRecord.next_run_at.is_not(None),
        CronJobRecord.next_run_at <= now).limit(1))
    if due is not None:
        return True
    return db.scalar(select(CronJobRunRecord.id).where(CronJobRunRecord.status == "queued").limit(1)) is not None


def _channel_work_due(db: Session) -> bool:
    if db.scalar(select(ChannelDeliveryRecord.run_id).where(
            ChannelDeliveryRecord.status.in_(("pending", "sending", "unknown"))).limit(1)) is not None:
        return True
    return db.scalar(select(ChannelMessageRecord.channel_id).where(
        ChannelMessageRecord.processed.is_(False),
        or_(ChannelMessageRecord.processing_until.is_(None),
            ChannelMessageRecord.processing_until <= utc_now())).limit(1)) is not None


def _produce_periodic(factory: sessionmaker[Session], settings: BackgroundSettings) -> int:
    """Enqueue low-frequency maintenance by wall-clock interval, one history row per actual run."""
    intervals = {
        "wecom.sync": 60.0,
        "memory.consolidation": 60.0,
        "memory.embedding": 60.0,
        "memory.retention": 3600.0,
        "governance.retention": 3600.0,
        "knowledge.graph.cleanup": 3600.0,
        "sandbox.reap": 60.0,
        "skill.reap": 300.0,
    }
    now = time.monotonic()
    created = 0
    for kind, interval in intervals.items():
        if now - _PERIODIC_NEXT.get(kind, -interval) < interval:
            continue
        _PERIODIC_NEXT[kind] = now
        with factory() as db, db.begin():
            enqueue(db, _spec(kind=kind, lane="maintenance", tenant_id=None, dedupe=kind, payload={},
                              max_attempts=2))
        created += 1
    return created


def _run_awaitable(value):
    if inspect.isawaitable(value):
        return asyncio.run(value)
    return value


def execute_claimed(factory: sessionmaker[Session], worker_id: str, job: ClaimedJob) -> str:
    """Run one claimed job in its own thread and return success/failed/cancelled/pending."""
    if is_cancelled(factory, job.id):
        return "cancelled"
    handler = _handlers().get(job.kind)
    if handler is None:
        raise PermanentJobFailure(f"unknown background job kind: {job.kind}")
    result = _run_awaitable(handler(factory, worker_id, job))
    if isinstance(result, str) and result == "pending":
        return "pending"
    if isinstance(result, str) and result == "cancelled":
        return "cancelled"
    if isinstance(result, str) and result == "failed":
        raise PermanentJobFailure("domain job failed")
    return "succeeded"


def run_once(factory: sessionmaker[Session], worker_id: str, settings: BackgroundSettings) -> bool:
    """Synchronous one-pass variant for ``--once`` and focused tests."""
    from nexus_platform.jobs import finish, retry
    produce_jobs(factory, settings)
    worked = False
    for lane in settings.lanes:
        claimed = claim_next(factory, worker_id=worker_id, lane=lane, lease_seconds=settings.lease_seconds)
        if claimed is None:
            continue
        worked = True
        try:
            state = execute_claimed(factory, worker_id, claimed)
            final = "cancelled" if is_cancelled(factory, claimed.id) or state == "cancelled" else "succeeded"
            finish(factory, claimed.id, worker_id, final)
        except RetryLater as exc:
            if is_cancelled(factory, claimed.id):
                finish(factory, claimed.id, worker_id, "cancelled", error=str(exc))
            elif claimed.attempts >= claimed.max_attempts:
                finish(factory, claimed.id, worker_id, "failed", error=str(exc))
            else:
                retry(factory, claimed.id, worker_id, error=str(exc), delay_seconds=exc.delay)
        except PermanentJobFailure as exc:
            finish(factory, claimed.id, worker_id, "failed", error=str(exc))
        except Exception as exc:
            delay = BACKOFF_SECONDS[min(max(0, claimed.attempts - 1), len(BACKOFF_SECONDS) - 1)]
            retry(factory, claimed.id, worker_id, error=f"{type(exc).__name__}: {exc}"[:2000],
                  delay_seconds=delay)
    return worked


def _handlers() -> dict[str, Callable[[sessionmaker, str, ClaimedJob], Any]]:
    return {
        "knowledge.index": _knowledge_domain,
        "knowledge.cleanup": _knowledge_domain,
        "knowledge.enrich": _knowledge_domain,
        "knowledge.wiki.synthesize": _knowledge_domain,
        "knowledge.wiki.index": _wiki_index,
        "knowledge.faq.index": _faq_index,
        "knowledge.graph.build": _graph_build,
        "knowledge.graph.cleanup": _graph_cleanup,
        "memory.capture": _memory_capture,
        "memory.consolidation": _memory_consolidation,
        "memory.embedding": _memory_embedding,
        "memory.retention": _memory_retention,
        "governance.retention": _governance_retention,
        "skill.install": _skill_install,
        "skill.reap": _skill_reap,
        "session.deletion": _session_deletion,
        "automation.schedule": _automation_schedule,
        "delivery.automation": _automation_delivery,
        "delivery.channel": _channel_delivery,
        "wecom.sync": _wecom_sync,
        "usage.record": _usage_record,
        "sandbox.reap": _sandbox_reap,
    }


def _knowledge_domain(factory, worker_id: str, job: ClaimedJob):
    from nexus_platform.knowledge import jobs as knowledge_jobs
    job_id = UUID(str(job.payload["domain_job_id"]))
    with factory() as db:
        row = db.get(KnowledgeJobRecord, job_id)
        if row is None:
            return "missing"
        if row.state == "cancelled":
            return "cancelled"
        if row.state in ("done", "failed"):
            return row.state
    state = _run_awaitable(knowledge_jobs.run_job(factory, job_id))
    if state == "pending":
        with factory() as db:
            row = db.get(KnowledgeJobRecord, job_id)
            delay = _delay_until(row.available_at if row else None, 30.0)
        raise RetryLater(delay, "knowledge domain job deferred")
    if state == "done" and job.kind == "knowledge.index":
        with factory() as db:
            row = db.get(KnowledgeJobRecord, job_id)
            kb_id = row.kb_id if row else None
        if kb_id is not None:
            knowledge_jobs.schedule_graph_if_idle(factory, kb_id)
    return state


def _wiki_index(factory, worker_id: str, job: ClaimedJob):
    from nexus_platform.knowledge import wiki_ingest
    return _run_awaitable(wiki_ingest.index_pending_for_base(factory, UUID(str(job.payload["kb_id"]))))


def _faq_index(factory, worker_id: str, job: ClaimedJob):
    from nexus_platform.knowledge import faq
    return _run_awaitable(faq.index_pending_for_base(factory, UUID(str(job.payload["kb_id"]))))


def _graph_build(factory, worker_id: str, job: ClaimedJob):
    from nexus_platform.knowledge.graph import build
    build_id = UUID(str(job.payload["build_id"]))
    _claim_graph_build(factory, build_id)
    state = _run_awaitable(build.run_build(factory, build_id))
    if state == "pending":
        with factory() as db:
            row = db.get(GraphBuildRecord, build_id)
            delay = _delay_until(row.available_at if row else None, 300.0)
        raise RetryLater(delay, "graph build deferred")
    return state


def _claim_graph_build(factory, build_id: UUID) -> None:
    from nexus_platform.knowledge.graph.build import INTERRUPTED

    with factory() as db, db.begin():
        row = db.get(GraphBuildRecord, build_id, with_for_update=True)
        if row is None or row.state not in ("pending", "running"):
            return
        now = utc_now()
        progress = dict(row.progress) if isinstance(row.progress, dict) else {}
        events = list(progress.get("events") or [])[-11:]
        if row.state == "pending":
            row.attempts += 1
            progress = {**progress, "events": [*events, {
                "at": now.isoformat(), "stage": row.stage or "extract", "message": "构建开始执行"}]}
        else:
            row.attempts += 1
            row.stage, row.error = "recovering", INTERRUPTED
            progress = {**progress, "recovered": True, "events": [*events, {
                "at": now.isoformat(), "stage": "recovering",
                "message": "检测到上次执行中断，正在恢复", "recovered": True}]}
        row.state, row.available_at, row.updated_at = "running", now + timedelta(minutes=10), now
        row.progress = progress


def _graph_cleanup(factory, worker_id: str, job: ClaimedJob):
    from nexus_platform.knowledge.graph.build import cleanup_orphans
    return _run_awaitable(cleanup_orphans(factory))


def _memory_capture(factory, worker_id: str, job: ClaimedJob):
    from nexus_worker.memory_capture import capture_tick
    return capture_tick(factory, worker_id)


def _memory_consolidation(factory, worker_id: str, job: ClaimedJob):
    from nexus_worker.memory_capture import consolidation_tick
    return consolidation_tick(factory, worker_id)


def _memory_embedding(factory, worker_id: str, job: ClaimedJob):
    from nexus_platform.memory.vectors import embedding_tick
    return _run_awaitable(embedding_tick(factory))


def _memory_retention(factory, worker_id: str, job: ClaimedJob):
    from nexus_platform.memory.retention import run_retention
    with factory() as db, db.begin():
        return run_retention(db)


def _governance_retention(factory, worker_id: str, job: ClaimedJob):
    from nexus_platform.governance.retention import run_retention
    with factory() as db:
        return run_retention(db)


def _skill_install(factory, worker_id: str, job: ClaimedJob):
    from nexus_platform.skills import install
    return install.run_build(factory, UUID(str(job.payload["version_id"])))


def _skill_reap(factory, worker_id: str, job: ClaimedJob):
    from nexus_platform.skills import install
    return install.reap(factory)


def _session_deletion(factory, worker_id: str, job: ClaimedJob):
    from nexus_platform.sessions.deletion import complete_deletion
    session_id = UUID(str(job.payload["session_id"]))
    with factory() as db:
        completed = complete_deletion(db, session_id)
    if not completed:
        raise RetryLater(30.0, "session deletion deferred")
    return "succeeded"


def _automation_schedule(factory, worker_id: str, job: ClaimedJob):
    from nexus_worker.schedule import schedule_tick
    return schedule_tick(factory)


def _automation_delivery(factory, worker_id: str, job: ClaimedJob):
    from nexus_worker.schedule import automation_delivery_tick
    return automation_delivery_tick(factory)


def _channel_delivery(factory, worker_id: str, job: ClaimedJob):
    from nexus_worker.channels import delivery_tick
    return delivery_tick(factory)


def _wecom_sync(factory, worker_id: str, job: ClaimedJob):
    from nexus_worker.wecom_sync import wecom_tick
    return wecom_tick(factory)


def _usage_record(factory, worker_id: str, job: ClaimedJob):
    from nexus_worker.__main__ import usage_tick
    return usage_tick(factory)


def _sandbox_reap(factory, worker_id: str, job: ClaimedJob):
    from nexus_worker.sandbox_runtime import reap_idle
    result = _run_awaitable(reap_idle())
    _reap_workspaces(factory)
    return result


def _reap_workspaces(factory) -> None:
    """仅回收有数据库归属且已终止的执行视图，以及已经撤权的成员目录。"""
    import re
    import shutil
    from contextlib import suppress
    from pathlib import Path
    from nexus_core.platform import RunStatus
    from nexus_platform.persistence.models import MembershipRecord, RunRecord
    from nexus_platform.tenants.service import reap_member_workspace
    from nexus_sandbox.settings import load_config

    with factory() as db:
        with db.begin():
            revoked = db.execute(select(MembershipRecord.tenant_id, MembershipRecord.user_id).where(
                MembershipRecord.status == "revoked")).all()
        for tenant, user in revoked:
            with suppress(OSError, ValueError):
                reap_member_workspace(db, tenant, user)
        views = Path(load_config().workspace_root).resolve() / "runtime" / "skill_views"
        if views.resolve() != views or not views.is_dir():
            return
        for view in views.iterdir():
            if not re.fullmatch(r"[0-9a-f-]{36}(?:-[0-9a-f]{12})?", view.name):
                continue
            with suppress(OSError, ValueError):
                run = db.get(RunRecord, UUID(view.name[:36]))
                if run and RunStatus(run.status).terminal and view.resolve() == view and view.is_dir():
                    shutil.rmtree(view)


class BackgroundScheduler:
    """Run the lane scheduler on the worker event loop until ``stopped`` is set."""

    def __init__(self, factory: sessionmaker[Session], worker_id: str, settings: BackgroundSettings,
                 stopped: threading.Event) -> None:
        self.factory, self.worker_id, self.settings, self.stopped = factory, worker_id, settings, stopped
        self.active: dict[str, set[asyncio.Task]] = {lane: set() for lane in settings.lanes}

    async def run(self) -> None:
        logger.info("Background scheduler started", extra={"worker_id": self.worker_id,
                                                          "lanes": self.settings.lanes})
        producer = asyncio.create_task(self._produce_loop())
        try:
            while not self.stopped.is_set():
                for lane, limit in self.settings.lanes.items():
                    while len(self.active[lane]) < limit and not self.stopped.is_set():
                        claimed = await asyncio.to_thread(
                            claim_next, self.factory, worker_id=self.worker_id, lane=lane,
                            lease_seconds=self.settings.lease_seconds)
                        if claimed is None:
                            break
                        task = asyncio.create_task(self._run_one(claimed))
                        self.active[lane].add(task)
                        task.add_done_callback(self.active[lane].discard)
                await asyncio.sleep(self.settings.poll_interval_seconds)
        finally:
            producer.cancel()
            tasks = {task for group in self.active.values() for task in group}
            if tasks:
                _, pending = await asyncio.wait(tasks, timeout=self.settings.stop_timeout_seconds)
                if pending:
                    logger.warning("Background jobs still running after stop timeout; leases will expire",
                                   extra={"count": len(pending)})
            logger.info("Background scheduler stopped", extra={"worker_id": self.worker_id})

    async def _produce_loop(self) -> None:
        while not self.stopped.is_set():
            try:
                await asyncio.to_thread(produce_jobs, self.factory, self.settings)
            except Exception:
                logger.warning("Background job producer failed", exc_info=True)
            await asyncio.sleep(self.settings.producer_interval_seconds)

    async def _run_one(self, job: ClaimedJob) -> None:
        beat = asyncio.create_task(self._heartbeat(job))
        try:
            state = await asyncio.to_thread(execute_claimed, self.factory, self.worker_id, job)
            cancelled = await asyncio.to_thread(is_cancelled, self.factory, job.id)
            final = "cancelled" if cancelled or state == "cancelled" else "succeeded"
            await asyncio.to_thread(finish, self.factory, job.id, self.worker_id, final)
        except RetryLater as exc:
            await asyncio.to_thread(self._retry, job, str(exc), exc.delay)
        except PermanentJobFailure as exc:
            await asyncio.to_thread(finish, self.factory, job.id, self.worker_id, "failed", error=str(exc))
        except Exception as exc:
            delay = BACKOFF_SECONDS[min(max(0, job.attempts - 1), len(BACKOFF_SECONDS) - 1)]
            await asyncio.to_thread(self._retry, job, f"{type(exc).__name__}: {exc}"[:2000], delay)
        finally:
            beat.cancel()

    def _retry(self, job: ClaimedJob, error: str, delay: float) -> None:
        if is_cancelled(self.factory, job.id):
            finish(self.factory, job.id, self.worker_id, "cancelled", error=error)
            return
        if job.attempts >= job.max_attempts:
            finish(self.factory, job.id, self.worker_id, "failed", error=error)
            return
        retry(self.factory, job.id, self.worker_id, error=error, delay_seconds=delay)

    async def _heartbeat(self, job: ClaimedJob) -> None:
        while True:
            await asyncio.sleep(self.settings.heartbeat_seconds)
            owned = await asyncio.to_thread(heartbeat, self.factory, job.id, self.worker_id,
                                            self.settings.lease_seconds)
            if not owned:
                return

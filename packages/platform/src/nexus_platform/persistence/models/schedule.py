"""Scheduled automation models (openspec 2026-12-09-automation-platform).

Tables owned here:
- ``cron_jobs``: automation definitions, schedule cursor, execution mode and delivery config.
- ``cron_job_runs``: durable per-fire ledger decoupling scheduled slots from platform ``runs``.
- ``notifications``: generic tenant-scoped in-app notifications.
- ``automation_deliveries``: proactive IM / Webhook delivery ledger decoupled from execution status.
- ``automation_event_rules`` & ``automation_event_inbox``: two-stage external event trigger rules & deduplicated inbox.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base


class CronJobRecord(Base):
    __tablename__ = 'cron_jobs'
    __table_args__ = (
        UniqueConstraint('session_id', name='uq_cron_jobs_session'),
        Index('ix_cron_jobs_due', 'state', 'next_run_at'),
        Index('ix_cron_jobs_owner', 'tenant_id', 'owner_user_id'),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    agent_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    model_profile_id: Mapped[UUID | None] = mapped_column(
        ForeignKey('model_profiles.id', ondelete='SET NULL'), nullable=True
    )
    #: Fixed session used only when ``session_mode == 'persistent'``; ``None`` for ``per_run`` tasks.
    session_id: Mapped[UUID | None] = mapped_column(ForeignKey('sessions.id', ondelete='SET NULL'), nullable=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False, default='', server_default='')
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    rule: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    #: ``active``, ``paused`` (manual), ``suspended`` (circuit-broken / auth lost) or ``completed`` (once / limit met).
    state: Mapped[str] = mapped_column(String(16), nullable=False, default='active', server_default='active')
    #: ``per_run`` (fresh automation session each fire) or ``persistent`` (shared session).
    session_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default='persistent', server_default='persistent'
    )
    carry_last_result: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text('false')
    )
    misfire_policy: Mapped[str] = mapped_column(String(16), nullable=False, default='skip', server_default='skip')
    overlap_policy: Mapped[str] = mapped_column(String(16), nullable=False, default='skip', server_default='skip')
    #: Option A autonomous access level: ``read_only`` or ``auto_write``.
    access_level: Mapped[str] = mapped_column(
        String(16), nullable=False, default='read_only', server_default='read_only'
    )
    limits: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    max_runs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    last_run_status: Mapped[str] = mapped_column(String(24), nullable=False, default='', server_default='')
    last_error: Mapped[str] = mapped_column(String(120), nullable=False, default='', server_default='')
    paused_reason: Mapped[str] = mapped_column(String(240), nullable=False, default='', server_default='')
    run_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    max_consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=3, server_default='3')
    notify_on_success: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text('false')
    )
    active_hours: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    delivery_config: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("'{}'")
    )
    #: Phase 3: natural-language stop rule; enables ``schedule_stop_current`` during runs.
    stop_condition: Mapped[str | None] = mapped_column(String(500), nullable=True)
    #: Phase 3: ``agent``, ``script_then_agent`` or ``script_only``.
    execution_mode: Mapped[str] = mapped_column(String(24), nullable=False, default='agent', server_default='agent')
    #: Phase 3: ``{"skill_name": "...", "script": "...", "args": [], "timeout_seconds": 300, "skip_agent_on_empty": false}``.
    pre_script: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    #: Phase 3: inject latest succeeded output of another own task in the same tenant.
    context_from_job_id: Mapped[UUID | None] = mapped_column(
        ForeignKey('cron_jobs.id', ondelete='SET NULL'), nullable=True
    )
    #: Phase 3: ``schedule``, ``event`` or ``hybrid``.
    trigger_mode: Mapped[str] = mapped_column(String(16), nullable=False, default='schedule', server_default='schedule')
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default='1')
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )


class CronJobRunRecord(Base):
    __tablename__ = 'cron_job_runs'
    __table_args__ = (
        CheckConstraint(
            "trigger_kind IN ('schedule','manual','misfire','event')",
            name='ck_cron_job_runs_trigger_kind',
        ),
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled','skipped','needs_attention')",
            name='ck_cron_job_runs_status',
        ),
        UniqueConstraint('job_id', 'scheduled_at', 'trigger_kind', name='uq_cron_job_runs_slot'),
        Index('ix_cron_job_runs_job_created', 'job_id', 'created_at'),
        Index('ix_cron_job_runs_active', 'job_id', 'status'),
        Index('ix_cron_job_runs_run_id', 'run_id'),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    job_id: Mapped[UUID] = mapped_column(ForeignKey('cron_jobs.id', ondelete='CASCADE'), nullable=False)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    trigger_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    session_id: Mapped[UUID | None] = mapped_column(ForeignKey('sessions.id', ondelete='SET NULL'), nullable=True)
    run_id: Mapped[UUID | None] = mapped_column(ForeignKey('runs.id', ondelete='SET NULL'), nullable=True)
    effective_config: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("'{}'")
    )
    answer_summary: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    error_code: Mapped[str] = mapped_column(String(80), nullable=False, default='', server_default='')
    error_detail: Mapped[str] = mapped_column(String(500), nullable=False, default='', server_default='')
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class NotificationRecord(Base):
    __tablename__ = 'notifications'
    __table_args__ = (
        Index('ix_notifications_user_list', 'tenant_id', 'user_id', 'created_at'),
        Index('ix_notifications_user_unread', 'tenant_id', 'user_id', 'read_at'),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    user_id: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    kind: Mapped[str] = mapped_column(String(48), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    link: Mapped[str] = mapped_column(String(300), nullable=False, default='', server_default='')
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default='', server_default='')
    source_id: Mapped[str] = mapped_column(String(64), nullable=False, default='', server_default='')
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("'{}'")
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AutomationDeliveryRecord(Base):
    __tablename__ = 'automation_deliveries'
    __table_args__ = (
        CheckConstraint(
            "event_kind IN ('completed','failed','paused')",
            name='ck_automation_deliveries_event_kind',
        ),
        CheckConstraint(
            "target_kind IN ('im_channel','webhook')",
            name='ck_automation_deliveries_target_kind',
        ),
        CheckConstraint(
            "status IN ('pending','sending','sent','suppressed','failed','unknown')",
            name='ck_automation_deliveries_status',
        ),
        UniqueConstraint('job_run_id', 'event_kind', 'target_key', name='uq_automation_deliveries_dedupe'),
        Index('ix_automation_deliveries_due', 'status', 'next_retry_at'),
        Index('ix_automation_deliveries_job_run', 'job_run_id', 'created_at'),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    job_run_id: Mapped[UUID] = mapped_column(ForeignKey('cron_job_runs.id', ondelete='CASCADE'), nullable=False)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    event_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    target_key: Mapped[str] = mapped_column(String(120), nullable=False)
    target_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    target_ref: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("'{}'")
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("'{}'")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='pending', server_default='pending')
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    remote_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_error: Mapped[str] = mapped_column(String(300), nullable=False, default='', server_default='')
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )


class AutomationEventRuleRecord(Base):
    __tablename__ = 'automation_event_rules'
    __table_args__ = (
        CheckConstraint(
            "source_kind IN ('webhook','kb_sync','market_alert','internal')",
            name='ck_automation_event_rules_source_kind',
        ),
        Index('ix_automation_event_rules_job', 'job_id'),
        Index('ix_automation_event_rules_tenant_source', 'tenant_id', 'source_kind', 'enabled'),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    job_id: Mapped[UUID] = mapped_column(ForeignKey('cron_jobs.id', ondelete='CASCADE'), nullable=False)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    filter_expr: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("'{}'")
    )
    dedupe_window_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=300, server_default='300')
    cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=60, server_default='60')
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text('true'))
    #: SHA-256 hex digest of webhook signing secret (or HMAC verification key hash).
    secret_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: Encrypted webhook HMAC secret (when using HMAC-SHA256 verification).
    secret_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_triggered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AutomationEventInboxRecord(Base):
    __tablename__ = 'automation_event_inbox'
    __table_args__ = (
        CheckConstraint(
            "filter_status IN ('passed','dropped_by_rule','deduped','cooldown','triggered')",
            name='ck_automation_event_inbox_status',
        ),
        UniqueConstraint('rule_id', 'external_event_id', name='uq_automation_event_inbox_ext'),
        Index('ix_automation_event_inbox_rule_time', 'rule_id', 'received_at'),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    rule_id: Mapped[UUID] = mapped_column(ForeignKey('automation_event_rules.id', ondelete='CASCADE'), nullable=False)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    external_event_id: Mapped[str] = mapped_column(String(160), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("'{}'")
    )
    filter_status: Mapped[str] = mapped_column(String(24), nullable=False)
    job_run_id: Mapped[UUID | None] = mapped_column(ForeignKey('cron_job_runs.id', ondelete='SET NULL'), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

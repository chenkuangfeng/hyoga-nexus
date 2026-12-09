"""Automation platform phases 1-3 (openspec 2026-12-09-automation-platform).

Revision ID: e2a4c6f8b0d1
Revises: a1b2c3d4e5f7
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'e2a4c6f8b0d1'
down_revision: Union[str, None] = 'a1b2c3d4e5f7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. sessions.kind (chat | automation)
    with op.batch_alter_table('sessions') as batch_op:
        batch_op.add_column(sa.Column('kind', sa.String(24), nullable=False, server_default='chat'))
    op.create_index('ix_sessions_tenant_kind_updated', 'sessions', ['tenant_id', 'kind', 'updated_at'])
    op.execute(sa.text("UPDATE sessions SET kind = 'automation' WHERE id IN (SELECT session_id FROM cron_jobs WHERE session_id IS NOT NULL)"))

    # 2. cron_jobs extended columns and nullable session_id / next_run_at
    with op.batch_alter_table('cron_jobs') as batch_op:
        batch_op.alter_column('session_id', existing_type=sa.Uuid(), nullable=True)
        batch_op.alter_column('next_run_at', existing_type=sa.DateTime(timezone=True), nullable=True)
        batch_op.add_column(sa.Column('model_profile_id', sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column('description', sa.String(500), nullable=False, server_default=''))
        batch_op.add_column(sa.Column('session_mode', sa.String(16), nullable=False, server_default='persistent'))
        batch_op.add_column(sa.Column('carry_last_result', sa.Boolean(), nullable=False, server_default=sa.text('false')))
        batch_op.add_column(sa.Column('misfire_policy', sa.String(16), nullable=False, server_default='skip'))
        batch_op.add_column(sa.Column('overlap_policy', sa.String(16), nullable=False, server_default='skip'))
        batch_op.add_column(sa.Column('access_level', sa.String(16), nullable=False, server_default='read_only'))
        batch_op.add_column(sa.Column('limits', sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
        batch_op.add_column(sa.Column('max_runs', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('end_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('last_success_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('last_run_status', sa.String(24), nullable=False, server_default=''))
        batch_op.add_column(sa.Column('paused_reason', sa.String(240), nullable=False, server_default=''))
        batch_op.add_column(sa.Column('consecutive_failures', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('max_consecutive_failures', sa.Integer(), nullable=False, server_default='3'))
        batch_op.add_column(sa.Column('notify_on_success', sa.Boolean(), nullable=False, server_default=sa.text('false')))
        batch_op.add_column(sa.Column('active_hours', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('delivery_config', sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
        batch_op.add_column(sa.Column('stop_condition', sa.String(500), nullable=True))
        batch_op.add_column(sa.Column('execution_mode', sa.String(24), nullable=False, server_default='agent'))
        batch_op.add_column(sa.Column('pre_script', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('context_from_job_id', sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column('trigger_mode', sa.String(16), nullable=False, server_default='schedule'))
        batch_op.add_column(sa.Column('version', sa.Integer(), nullable=False, server_default='1'))
        batch_op.add_column(sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.create_foreign_key('fk_cron_jobs_model_profile', 'model_profiles', ['model_profile_id'], ['id'], ondelete='SET NULL')
        batch_op.create_foreign_key('fk_cron_jobs_context_from', 'cron_jobs', ['context_from_job_id'], ['id'], ondelete='SET NULL')
    op.execute(sa.text("UPDATE cron_jobs SET updated_at = created_at WHERE updated_at IS NULL"))
    with op.batch_alter_table('cron_jobs') as batch_op:
        batch_op.alter_column('updated_at', existing_type=sa.DateTime(timezone=True), nullable=False)

    # 3. cron_job_runs
    op.create_table(
        'cron_job_runs',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('job_id', sa.Uuid(), sa.ForeignKey('cron_jobs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('owner_user_id', sa.Uuid(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('scheduled_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('trigger_kind', sa.String(16), nullable=False),
        sa.Column('status', sa.String(24), nullable=False),
        sa.Column('session_id', sa.Uuid(), sa.ForeignKey('sessions.id', ondelete='SET NULL'), nullable=True),
        sa.Column('run_id', sa.Uuid(), sa.ForeignKey('runs.id', ondelete='SET NULL'), nullable=True),
        sa.Column('effective_config', sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column('answer_summary', sa.Text(), nullable=False, server_default=''),
        sa.Column('error_code', sa.String(80), nullable=False, server_default=''),
        sa.Column('error_detail', sa.String(500), nullable=False, server_default=''),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("trigger_kind IN ('schedule','manual','misfire','event')", name='ck_cron_job_runs_trigger_kind'),
        sa.CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled','skipped','needs_attention')",
            name='ck_cron_job_runs_status',
        ),
        sa.UniqueConstraint('job_id', 'scheduled_at', 'trigger_kind', name='uq_cron_job_runs_slot'),
    )
    op.create_index('ix_cron_job_runs_job_created', 'cron_job_runs', ['job_id', 'created_at'])
    op.create_index('ix_cron_job_runs_active', 'cron_job_runs', ['job_id', 'status'])
    op.create_index('ix_cron_job_runs_run_id', 'cron_job_runs', ['run_id'])

    # 4. notifications
    op.create_table(
        'notifications',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('tenant_id', sa.Uuid(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', sa.Uuid(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(48), nullable=False),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('body', sa.Text(), nullable=False, server_default=''),
        sa.Column('link', sa.String(300), nullable=False, server_default=''),
        sa.Column('source_type', sa.String(32), nullable=False, server_default=''),
        sa.Column('source_id', sa.String(64), nullable=False, server_default=''),
        sa.Column('metadata_json', sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column('read_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_notifications_user_list', 'notifications', ['tenant_id', 'user_id', 'created_at'])
    op.create_index('ix_notifications_user_unread', 'notifications', ['tenant_id', 'user_id', 'read_at'])

    # 5. automation_deliveries
    op.create_table(
        'automation_deliveries',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('job_run_id', sa.Uuid(), sa.ForeignKey('cron_job_runs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('event_kind', sa.String(24), nullable=False),
        sa.Column('target_key', sa.String(120), nullable=False),
        sa.Column('target_kind', sa.String(24), nullable=False),
        sa.Column('target_ref', sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column('payload', sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column('status', sa.String(16), nullable=False, server_default='pending'),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('next_retry_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('lease_until', sa.DateTime(timezone=True), nullable=True),
        sa.Column('remote_id', sa.String(255), nullable=True),
        sa.Column('last_error', sa.String(300), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("event_kind IN ('completed','failed','paused')", name='ck_automation_deliveries_event_kind'),
        sa.CheckConstraint("target_kind IN ('im_channel','webhook')", name='ck_automation_deliveries_target_kind'),
        sa.CheckConstraint(
            "status IN ('pending','sending','sent','suppressed','failed','unknown')",
            name='ck_automation_deliveries_status',
        ),
        sa.UniqueConstraint('job_run_id', 'event_kind', 'target_key', name='uq_automation_deliveries_dedupe'),
    )
    op.create_index('ix_automation_deliveries_due', 'automation_deliveries', ['status', 'next_retry_at'])
    op.create_index('ix_automation_deliveries_job_run', 'automation_deliveries', ['job_run_id', 'created_at'])

    # 6. automation_event_rules & automation_event_inbox
    op.create_table(
        'automation_event_rules',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('job_id', sa.Uuid(), sa.ForeignKey('cron_jobs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('name', sa.String(120), nullable=False),
        sa.Column('source_kind', sa.String(24), nullable=False),
        sa.Column('filter_expr', sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column('dedupe_window_seconds', sa.Integer(), nullable=False, server_default='300'),
        sa.Column('cooldown_seconds', sa.Integer(), nullable=False, server_default='60'),
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('secret_hash', sa.String(64), nullable=True),
        sa.Column('secret_ciphertext', sa.Text(), nullable=True),
        sa.Column('last_triggered_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "source_kind IN ('webhook','kb_sync','market_alert','internal')",
            name='ck_automation_event_rules_source_kind',
        ),
    )
    op.create_index('ix_automation_event_rules_job', 'automation_event_rules', ['job_id'])
    op.create_index('ix_automation_event_rules_tenant_source', 'automation_event_rules', ['tenant_id', 'source_kind', 'enabled'])

    op.create_table(
        'automation_event_inbox',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('rule_id', sa.Uuid(), sa.ForeignKey('automation_event_rules.id', ondelete='CASCADE'), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('external_event_id', sa.String(160), nullable=False),
        sa.Column('payload', sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column('filter_status', sa.String(24), nullable=False),
        sa.Column('job_run_id', sa.Uuid(), sa.ForeignKey('cron_job_runs.id', ondelete='SET NULL'), nullable=True),
        sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "filter_status IN ('passed','dropped_by_rule','deduped','cooldown','triggered')",
            name='ck_automation_event_inbox_status',
        ),
        sa.UniqueConstraint('rule_id', 'external_event_id', name='uq_automation_event_inbox_ext'),
    )
    op.create_index('ix_automation_event_inbox_rule_time', 'automation_event_inbox', ['rule_id', 'received_at'])


def downgrade() -> None:
    op.drop_index('ix_automation_event_inbox_rule_time', table_name='automation_event_inbox')
    op.drop_table('automation_event_inbox')
    op.drop_index('ix_automation_event_rules_tenant_source', table_name='automation_event_rules')
    op.drop_index('ix_automation_event_rules_job', table_name='automation_event_rules')
    op.drop_table('automation_event_rules')
    op.drop_index('ix_automation_deliveries_job_run', table_name='automation_deliveries')
    op.drop_index('ix_automation_deliveries_due', table_name='automation_deliveries')
    op.drop_table('automation_deliveries')
    op.drop_index('ix_notifications_user_unread', table_name='notifications')
    op.drop_index('ix_notifications_user_list', table_name='notifications')
    op.drop_table('notifications')
    op.drop_index('ix_cron_job_runs_run_id', table_name='cron_job_runs')
    op.drop_index('ix_cron_job_runs_active', table_name='cron_job_runs')
    op.drop_index('ix_cron_job_runs_job_created', table_name='cron_job_runs')
    op.drop_table('cron_job_runs')

    with op.batch_alter_table('cron_jobs') as batch_op:
        batch_op.drop_constraint('fk_cron_jobs_context_from', type_='foreignkey')
        batch_op.drop_constraint('fk_cron_jobs_model_profile', type_='foreignkey')
        for column in (
            'updated_at', 'version', 'trigger_mode', 'context_from_job_id', 'pre_script', 'execution_mode',
            'stop_condition', 'delivery_config', 'active_hours', 'notify_on_success',
            'max_consecutive_failures', 'consecutive_failures', 'paused_reason', 'last_run_status',
            'last_success_at', 'end_at', 'max_runs', 'limits', 'access_level', 'overlap_policy',
            'misfire_policy', 'carry_last_result', 'session_mode', 'description', 'model_profile_id',
        ):
            batch_op.drop_column(column)
        batch_op.alter_column('next_run_at', existing_type=sa.DateTime(timezone=True), nullable=False)
        batch_op.alter_column('session_id', existing_type=sa.Uuid(), nullable=False)

    op.drop_index('ix_sessions_tenant_kind_updated', table_name='sessions')
    with op.batch_alter_table('sessions') as batch_op:
        batch_op.drop_column('kind')

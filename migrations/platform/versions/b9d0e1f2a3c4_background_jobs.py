"""Unified background job scheduling outside Run execution."""
from alembic import op
import sqlalchemy as sa

revision = 'b9d0e1f2a3c4'
down_revision = 'a8c9d0e1f2b3'
branch_labels = depends_on = None

ACTIVE = "state IN ('pending','running') AND dedupe_key IS NOT NULL"


def upgrade():
    op.create_table(
        'background_jobs',
        sa.Column('id', sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=True),
        sa.Column('kind', sa.String(length=64), nullable=False),
        sa.Column('lane', sa.String(length=32), nullable=False),
        sa.Column('priority', sa.Integer(), nullable=False, server_default='100'),
        sa.Column('dedupe_key', sa.String(length=255), nullable=True),
        sa.Column('state', sa.String(length=16), nullable=False, server_default='pending'),
        sa.Column('payload', sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column('run_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('max_attempts', sa.Integer(), nullable=False, server_default='4'),
        sa.Column('lease_owner', sa.String(length=128), nullable=True),
        sa.Column('lease_until', sa.DateTime(timezone=True), nullable=True),
        sa.Column('heartbeat_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('cancellation_requested_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('resource_kind', sa.String(length=64), nullable=True),
        sa.Column('resource_id', sa.String(length=255), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("state IN ('pending','running','succeeded','failed','cancelled')",
                           name='ck_background_jobs_state'),
        sa.CheckConstraint('attempts >= 0 AND max_attempts >= 1', name='ck_background_jobs_attempts'),
    )
    op.create_index('ix_background_jobs_due', 'background_jobs', ['state', 'lane', 'run_at', 'priority'])
    op.create_index('ix_background_jobs_tenant_created', 'background_jobs', ['tenant_id', 'created_at'])
    op.create_index('uq_background_jobs_active_dedupe', 'background_jobs', ['dedupe_key'], unique=True,
                    sqlite_where=sa.text(ACTIVE), postgresql_where=sa.text(ACTIVE))


def downgrade():
    op.drop_index('uq_background_jobs_active_dedupe', table_name='background_jobs')
    op.drop_index('ix_background_jobs_tenant_created', table_name='background_jobs')
    op.drop_index('ix_background_jobs_due', table_name='background_jobs')
    op.drop_table('background_jobs')

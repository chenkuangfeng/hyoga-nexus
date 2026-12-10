"""Create run_snapshots table for versioned approval suspension snapshots."""
from alembic import op
import sqlalchemy as sa

revision = 'f3b5d7e9a1c2'
down_revision = 'e2a4c6f8b0d1'
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        'run_snapshots',
        sa.Column('id', sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column('run_id', sa.Uuid(as_uuid=True), sa.ForeignKey('runs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('approval_id', sa.Uuid(as_uuid=True), sa.ForeignKey('action_approvals.id', ondelete='SET NULL'), nullable=True),
        sa.Column('snapshot_version', sa.Integer(), nullable=False),
        sa.Column('binding_hash', sa.String(length=64), nullable=False),
        sa.Column('progress', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_run_snapshots_run_created', 'run_snapshots', ['run_id', 'created_at'])


def downgrade():
    op.drop_index('ix_run_snapshots_run_created', table_name='run_snapshots')
    op.drop_table('run_snapshots')

"""上下文覆盖元数据和按会话/模型策略隔离的恢复状态。"""
from alembic import op
import sqlalchemy as sa
revision = 'a7d3e5f80912'
down_revision = '96ea04c3fb52'
branch_labels = depends_on = None


def upgrade() -> None:
    op.add_column('context_summaries', sa.Column('summary_metadata', sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
    op.create_table('context_compaction_states',
        sa.Column('session_id', sa.Uuid(), sa.ForeignKey('sessions.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('scope_key', sa.String(64), primary_key=True),
        sa.Column('tenant_id', sa.Uuid(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('state', sa.JSON(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False))


def downgrade() -> None:
    op.drop_table('context_compaction_states')
    with op.batch_alter_table('context_summaries') as batch:
        batch.drop_column('summary_metadata')

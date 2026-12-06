"""短期共享会话准备缓存。"""
from alembic import op
import sqlalchemy as sa

revision = '82f61bd1c870'
down_revision = 'c9f508172b4d'
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        'conversation_preparation',
        sa.Column('key', sa.String(64), primary_key=True),
        sa.Column('tenant_id', sa.Uuid(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', sa.Uuid(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('agent_version_id', sa.Uuid(), sa.ForeignKey('agent_versions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('session_id', sa.Uuid(), sa.ForeignKey('sessions.id', ondelete='CASCADE'), nullable=True),
        sa.Column('prepared_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('payload', sa.JSON(), nullable=False),
    )
    op.create_index('ix_conversation_preparation_expires', 'conversation_preparation', ['expires_at'])


def downgrade():
    op.drop_table('conversation_preparation')

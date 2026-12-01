"""平台级 Native 运行默认值与硬上限。"""
from alembic import op
import sqlalchemy as sa

revision = '85df93b2ea41'
down_revision = '74ce82a1d930'
branch_labels = depends_on = None


def upgrade() -> None:
    op.create_table('global_runtime_settings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('defaults', sa.JSON(), nullable=False),
        sa.Column('hard_limits', sa.JSON(), nullable=False),
        sa.CheckConstraint('id = 1', name='ck_global_runtime_singleton'),
        sa.PrimaryKeyConstraint('id'))


def downgrade() -> None:
    op.drop_table('global_runtime_settings')

"""按空间保存部分 Native 运行默认值，不复制平台默认。"""
from alembic import op
import sqlalchemy as sa
revision = 'b8e4f601923a'
down_revision = 'a7d3e5f80912'
branch_labels = depends_on = None


def upgrade() -> None:
    op.create_table('tenant_runtime_settings',
        sa.Column('tenant_id', sa.Uuid(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('overrides', sa.JSON(), nullable=False))


def downgrade() -> None:
    op.drop_table('tenant_runtime_settings')

"""持久保存受控的运行失败来源和预算计数，不重写历史失败。"""
from alembic import op
import sqlalchemy as sa
revision = '96ea04c3fb52'
down_revision = '85df93b2ea41'
branch_labels = depends_on = None


def upgrade() -> None:
    op.add_column('runs', sa.Column('error_details', sa.JSON(), nullable=False, server_default=sa.text("'{}'")))


def downgrade() -> None:
    with op.batch_alter_table('runs') as batch:
        batch.drop_column('error_details')

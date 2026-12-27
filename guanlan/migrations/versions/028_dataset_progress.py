"""每次采集只保留最近一次数据集摘要。"""

from alembic import op

revision = "028"
down_revision = "027"


def upgrade():
    op.execute("ALTER TABLE job ADD COLUMN dataset_progress jsonb")


def downgrade():
    op.execute("ALTER TABLE job DROP COLUMN dataset_progress")

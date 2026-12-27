"""自选与全市场共用本地技术指标服务，保留计划配置。"""

from alembic import op

revision = "027"
down_revision = "026"


def upgrade():
    """触发旧进度回放以补齐技术指标，保留原计划和已有分数。"""
    op.execute("UPDATE score_progress SET checked_at='1970-01-01 00:00:00+00'")


def downgrade():
    """已回放的数据继续有效，无需调整计划。"""

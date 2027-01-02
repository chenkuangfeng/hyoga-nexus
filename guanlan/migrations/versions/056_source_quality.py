"""按来源保存最近一次全库核查摘要，与个股计划范围独立。"""

from alembic import op

revision = "056"
down_revision = "055"


def upgrade():
    """仅保留一个完整发布的摘要，不保存证券列表或原始响应。"""
    op.execute("""CREATE TABLE source_quality_snapshot (
        singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
        checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        metrics jsonb NOT NULL
    )""")


def downgrade():
    """移除可重新生成的摘要。"""
    op.execute("DROP TABLE source_quality_snapshot")

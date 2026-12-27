"""可重建的个股质量摘要和每日监控趋势。"""

from alembic import op

revision = "025"
down_revision = "024"


def upgrade():
    """只存统计，按检查范围隔离，避免复制行情明细。"""
    op.execute("""
        CREATE TABLE security_quality_summary (
            symbol text PRIMARY KEY, scope text NOT NULL, checked_at timestamptz NOT NULL,
            metrics jsonb NOT NULL
        );
        CREATE TABLE dataset_quality_summary (
            day date PRIMARY KEY, scope text NOT NULL, checked_at timestamptz NOT NULL,
            metrics jsonb NOT NULL
        )
    """)


def downgrade():
    """移除本地缓存及历史统计，业务数据不受影响。"""
    op.execute("DROP TABLE security_quality_summary, dataset_quality_summary")

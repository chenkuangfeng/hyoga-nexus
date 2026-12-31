"""采集任务恢复位置和稀疏数据的独立覆盖段。"""

from alembic import op

revision = "042"
down_revision = "041"


def upgrade():
    """旧水位延续原有边界解释，新请求在提交时合并覆盖段。"""
    op.execute("""
        ALTER TABLE sync_cursor ADD COLUMN covered_dates datemultirange;
        ALTER TABLE collection_plan ADD COLUMN revisions jsonb NOT NULL DEFAULT '{}';
        ALTER TABLE job ADD COLUMN completed_units integer NOT NULL DEFAULT 0;
    """)


def downgrade():
    """保留实收、原始水位和任务结果。"""
    op.execute("""
        ALTER TABLE sync_cursor DROP COLUMN covered_dates;
        ALTER TABLE collection_plan DROP COLUMN revisions;
        ALTER TABLE job DROP COLUMN completed_units;
    """)

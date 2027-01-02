"""股票实际日期与已核对边界分存，允许同一执行器的不同数据集并行。"""

from alembic import op

revision = "055"
down_revision = "054"


def upgrade():
    op.execute("""
    CREATE TABLE stock_collection_cursor (
      symbol text NOT NULL, dataset text NOT NULL, earliest_date date, latest_date date,
      checked_from date, checked_until date, provider text NOT NULL,
      last_success_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(symbol,dataset),
      CHECK (earliest_date <= latest_date AND checked_from <= checked_until)
    );
    CREATE INDEX stock_cursor_dataset ON stock_collection_cursor(dataset,checked_until);
    DROP INDEX collection_active;
    CREATE UNIQUE INDEX collection_active ON job(schedule_code,coalesce(payload->>'unit_dataset',''))
      WHERE kind='collection' AND state IN ('queued','running');
    """)


def downgrade():
    """尚有同执行器并行任务时由唯一索引阻止回退。"""
    op.execute("""
    DROP INDEX collection_active;
    CREATE UNIQUE INDEX collection_active ON job(schedule_code)
      WHERE kind='collection' AND state IN ('queued','running');
    DROP TABLE stock_collection_cursor;
    """)

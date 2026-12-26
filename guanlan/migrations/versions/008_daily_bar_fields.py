"""为 daily_bar 补齐成交量、成交额、换手率、昨收、涨跌幅与振幅字段。"""

from alembic import op

revision = "008"
down_revision = "007"


def upgrade():
    op.execute("""
    ALTER TABLE daily_bar
      ADD COLUMN IF NOT EXISTS previous_close numeric,
      ADD COLUMN IF NOT EXISTS raw_volume numeric,
      ADD COLUMN IF NOT EXISTS volume_unit text,
      ADD COLUMN IF NOT EXISTS volume numeric,
      ADD COLUMN IF NOT EXISTS amount numeric,
      ADD COLUMN IF NOT EXISTS turnover numeric,
      ADD COLUMN IF NOT EXISTS change numeric,
      ADD COLUMN IF NOT EXISTS change_pct numeric,
      ADD COLUMN IF NOT EXISTS amplitude numeric;

    CREATE OR REPLACE VIEW current_bar AS
    SELECT DISTINCT ON (symbol, day) *
    FROM daily_bar
    ORDER BY symbol, day DESC, fetched_at DESC;
    """)


def downgrade():
    op.execute("""
    DROP VIEW IF EXISTS current_bar;
    ALTER TABLE daily_bar
      DROP COLUMN IF EXISTS amplitude,
      DROP COLUMN IF EXISTS change_pct,
      DROP COLUMN IF EXISTS change,
      DROP COLUMN IF EXISTS turnover,
      DROP COLUMN IF EXISTS amount,
      DROP COLUMN IF EXISTS volume,
      DROP COLUMN IF EXISTS volume_unit,
      DROP COLUMN IF EXISTS raw_volume,
      DROP COLUMN IF EXISTS previous_close;

    CREATE VIEW current_bar AS
    SELECT DISTINCT ON (symbol, day) *
    FROM daily_bar
    ORDER BY symbol, day DESC, fetched_at DESC;
    """)

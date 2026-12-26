"""将所有来源日线统一收敛到专用结构化表 daily_bar，并迁移历史 collected 日线数据。"""

from alembic import op

revision = "009"
down_revision = "008"


def upgrade():
    op.execute("""
    ALTER TABLE daily_bar
      ADD COLUMN IF NOT EXISTS reference_price numeric,
      ADD COLUMN IF NOT EXISTS turnover_basis text;

    ALTER TABLE daily_bar DROP CONSTRAINT IF EXISTS daily_bar_pkey;
    ALTER TABLE daily_bar ADD PRIMARY KEY (symbol, day, provider, fetched_at);

    CREATE INDEX IF NOT EXISTS daily_bar_day_symbol_idx
      ON daily_bar (day DESC, symbol);

    CREATE OR REPLACE VIEW current_bar AS
    SELECT DISTINCT ON (symbol, day) *
    FROM daily_bar
    ORDER BY symbol, day DESC, fetched_at DESC;

    INSERT INTO daily_bar(
      symbol, day, fetched_at, provider, currency, adjust,
      opening, high, low, closing,
      previous_close, reference_price, raw_volume, volume_unit, volume,
      amount, turnover, turnover_basis, change, change_pct, amplitude, job_id
    )
    SELECT
      c.symbol,
      c.business_date,
      c.fetched_at,
      c.provider,
      COALESCE(NULLIF(c.body->>'currency', ''), CASE WHEN c.market='HK' THEN 'HKD' ELSE 'CNY' END),
      COALESCE(NULLIF(c.body->>'adjust', ''), 'none'),
      (c.body->>'open')::numeric,
      (c.body->>'high')::numeric,
      (c.body->>'low')::numeric,
      (c.body->>'close')::numeric,
      NULLIF(c.body->>'previous_close', '')::numeric,
      NULLIF(c.body->>'reference_price', '')::numeric,
      NULLIF(c.body->>'raw_volume', '')::numeric,
      NULLIF(c.body->>'volume_unit', ''),
      NULLIF(c.body->>'volume', '')::numeric,
      NULLIF(c.body->>'amount', '')::numeric,
      NULLIF(c.body->>'turnover', '')::numeric,
      NULLIF(c.body->>'turnover_basis', ''),
      NULLIF(c.body->>'change', '')::numeric,
      NULLIF(c.body->>'change_pct', '')::numeric,
      NULLIF(c.body->>'amplitude', '')::numeric,
      c.job_id
    FROM collected c
    WHERE c.dataset = '日线'
      AND c.symbol <> ''
      AND c.body ? 'open' AND c.body ? 'high' AND c.body ? 'low' AND c.body ? 'close'
    ON CONFLICT DO NOTHING;

    DELETE FROM collected WHERE dataset = '日线';
    """)


def downgrade():
    op.execute("""
    DROP VIEW IF EXISTS current_bar;
    DROP INDEX IF EXISTS daily_bar_day_symbol_idx;
    ALTER TABLE daily_bar DROP CONSTRAINT IF EXISTS daily_bar_pkey;
    ALTER TABLE daily_bar ADD PRIMARY KEY (symbol, day, fetched_at);
    ALTER TABLE daily_bar
      DROP COLUMN IF EXISTS turnover_basis,
      DROP COLUMN IF EXISTS reference_price;

    CREATE VIEW current_bar AS
    SELECT DISTINCT ON (symbol, day) *
    FROM daily_bar
    ORDER BY symbol, day DESC, fetched_at DESC;
    """)

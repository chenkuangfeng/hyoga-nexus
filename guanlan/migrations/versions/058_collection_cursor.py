"""统一采集确认边界、实收日期和刷新记录。"""

from alembic import op

revision = "058"
down_revision = "057"


def upgrade():
    """旧请求只证明检查边界，逐股实收以文件提交记录为准。"""
    op.execute("""
    ALTER TABLE collection_plan ADD COLUMN refresh_minutes jsonb NOT NULL DEFAULT '{}';
    CREATE TABLE collection_cursor (
        dataset text NOT NULL, market text NOT NULL, symbol text NOT NULL DEFAULT '',
        object_type text GENERATED ALWAYS AS (
            CASE WHEN symbol='' THEN 'market'
                 WHEN dataset LIKE '指数%' THEN 'index'
                 WHEN dataset LIKE '基金%' THEN 'fund'
                 WHEN dataset LIKE '同花顺%' AND symbol NOT LIKE '__.%' THEN 'board'
                 WHEN symbol LIKE '__.%' THEN 'stock' ELSE 'subject' END
        ) STORED,
        earliest_date date, latest_date date, checked_from date, checked_until date,
        requested_from date, provider text, last_refresh_date date, row_count integer,
        last_synced_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(dataset,market,symbol),
        CHECK (earliest_date<=latest_date AND checked_from<=checked_until AND row_count>=0)
    );
    INSERT INTO collection_cursor(dataset,market,symbol,checked_from,checked_until,requested_from,last_synced_at)
        SELECT dataset,market,symbol,earliest_date,latest_date,requested_from,last_synced_at FROM sync_cursor
        WHERE split_part(dataset,':',2) <> 'prefix';
    INSERT INTO collection_cursor AS c(dataset,market,symbol,earliest_date,latest_date,
        checked_from,checked_until,provider,last_synced_at)
        SELECT CASE WHEN dataset='交易状态' AND provider='baostock' THEN '交易状态:baostock'
                    WHEN dataset='复权因子' AND provider='eastmoney' THEN '复权因子:back_close_ratio'
                    WHEN dataset='复权因子' AND provider='tushare_pro' THEN '复权因子:tushare_adj_factor'
                    ELSE dataset END,split_part(symbol,'.',1),symbol,earliest_date,latest_date,
            checked_from,checked_until,provider,last_success_at FROM stock_collection_cursor
        ON CONFLICT(dataset,market,symbol) DO UPDATE SET
            earliest_date=excluded.earliest_date,latest_date=excluded.latest_date,
            checked_from=least(c.checked_from,excluded.checked_from),
            checked_until=greatest(c.checked_until,excluded.checked_until),
            provider=excluded.provider,last_synced_at=greatest(c.last_synced_at,excluded.last_synced_at);
    CREATE INDEX collection_cursor_symbol ON collection_cursor(symbol,dataset);
    DROP TABLE sync_cursor, stock_collection_cursor;
    """)


def downgrade():
    """按旧结构恢复首尾，旧版区间并集保持未知。"""
    op.execute("""
    CREATE TABLE sync_cursor (
        dataset text NOT NULL,market text NOT NULL,symbol text NOT NULL DEFAULT '',
        earliest_date date,latest_date date,last_synced_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        requested_from date,covered_dates datemultirange,PRIMARY KEY(dataset,market,symbol)
    );
    INSERT INTO sync_cursor SELECT dataset,market,symbol,checked_from,checked_until,last_synced_at,
        requested_from,NULL FROM collection_cursor;
    CREATE TABLE stock_collection_cursor (
        symbol text NOT NULL,dataset text NOT NULL,earliest_date date,latest_date date,
        checked_from date,checked_until date,provider text NOT NULL,
        last_success_at timestamptz NOT NULL DEFAULT clock_timestamp(),PRIMARY KEY(symbol,dataset),
        CHECK (earliest_date<=latest_date AND checked_from<=checked_until)
    );
    CREATE INDEX stock_cursor_dataset ON stock_collection_cursor(dataset,checked_until);
    INSERT INTO stock_collection_cursor SELECT symbol,dataset,earliest_date,latest_date,
        checked_from,checked_until,provider,last_synced_at FROM collection_cursor
        WHERE object_type='stock' AND provider IS NOT NULL;
    DROP TABLE collection_cursor;
    ALTER TABLE collection_plan DROP COLUMN refresh_minutes;
    """)

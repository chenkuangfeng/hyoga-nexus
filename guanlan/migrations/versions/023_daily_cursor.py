"""合并日线采集状态，证券名称只按主表解析，个人别名独立保存。"""

from alembic import op

revision = "023"
down_revision = "022"


def upgrade():
    """保留旧请求起点及独立的区间水位，无法确认来源的旧显示名作为个人别名保留。"""
    op.execute("""
        ALTER TABLE sync_cursor ADD COLUMN requested_from date;
        INSERT INTO sync_cursor(dataset,market,symbol,requested_from,last_synced_at)
        SELECT '日线',split_part(symbol,'.',1),symbol,requested_from,checked_at FROM daily_source
        ON CONFLICT (dataset,market,symbol) DO UPDATE SET
          requested_from=excluded.requested_from,
          last_synced_at=greatest(sync_cursor.last_synced_at,excluded.last_synced_at);

        CREATE VIEW security_directory AS
        SELECT DISTINCT ON (symbol) symbol,market,coalesce(name,'') AS name
        FROM security_master
        WHERE symbol <> '' AND business_date <= (now() AT TIME ZONE 'Asia/Shanghai')::date
        ORDER BY symbol,business_date DESC,updated_at DESC,id DESC;
    """)
    for table in ("watchlist_item", "watchlist_archive"):
        op.execute(f"""
            ALTER TABLE {table} RENAME COLUMN name TO alias;
            UPDATE {table} w SET alias='' WHERE w.alias<>'' AND (
                EXISTS (SELECT FROM security_master m WHERE m.symbol=w.symbol AND m.name=w.alias)
                OR EXISTS (SELECT FROM daily_source d WHERE d.symbol=w.symbol AND d.name=w.alias)
                OR EXISTS (SELECT FROM quote_snapshot q WHERE q.symbol=w.symbol AND q.name=w.alias)
            )
        """)
    op.execute("DROP TABLE daily_source")


def downgrade():
    """重建日线状态及旧显示名，已移除的来源名称由当前证券名补齐。"""
    op.execute("""
        CREATE TABLE daily_source (
            symbol text PRIMARY KEY, name text NOT NULL, checked_at timestamptz NOT NULL,
            requested_from date NOT NULL
        );
        INSERT INTO daily_source
        SELECT c.symbol,coalesce(m.name,''),c.last_synced_at,c.requested_from
        FROM sync_cursor c LEFT JOIN security_directory m USING(symbol)
        WHERE c.dataset='日线' AND c.requested_from IS NOT NULL;
        ALTER TABLE sync_cursor DROP COLUMN requested_from;
    """)
    for table in ("watchlist_item", "watchlist_archive"):
        op.execute(f"""
            ALTER TABLE {table} RENAME COLUMN alias TO name;
            UPDATE {table} w SET name=m.name FROM security_directory m
            WHERE w.symbol=m.symbol AND w.name=''
        """)
    op.execute("DROP VIEW security_directory")

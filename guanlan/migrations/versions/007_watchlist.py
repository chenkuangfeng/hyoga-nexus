"""新增我的自选与自定义分组表，并将既有任务证券范围回填至自选。"""

from alembic import op

revision = "007"
down_revision = "006"


def upgrade():
    op.execute("""
    CREATE TABLE watchlist_group (
      id bigserial PRIMARY KEY,
      name text UNIQUE NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 48),
      sort_order integer NOT NULL DEFAULT 0,
      created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE TABLE watchlist_item (
      symbol text PRIMARY KEY CHECK (symbol ~ '^((SH|SZ|BJ)\\.[0-9]{6}|HK\\.[0-9]{5})$'),
      market text NOT NULL CHECK (market IN ('SH','SZ','BJ','HK')),
      name text NOT NULL DEFAULT '',
      note text NOT NULL DEFAULT '',
      added_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE TABLE watchlist_item_group (
      symbol text NOT NULL REFERENCES watchlist_item(symbol) ON DELETE CASCADE,
      group_id bigint NOT NULL REFERENCES watchlist_group(id) ON DELETE CASCADE,
      PRIMARY KEY (symbol, group_id)
    );
    CREATE INDEX watchlist_item_group_gid ON watchlist_item_group(group_id);

    INSERT INTO watchlist_item(symbol, market, name)
    SELECT DISTINCT s, split_part(s, '.', 1), COALESCE(ds.name, '')
    FROM schedule_task st
    CROSS JOIN LATERAL jsonb_array_elements_text(
      COALESCE(st.schedule_config->'collection'->'symbols', '[]'::jsonb)
    ) AS x(s)
    LEFT JOIN daily_source ds ON ds.symbol = s
    WHERE s ~ '^((SH|SZ|BJ)\\.[0-9]{6}|HK\\.[0-9]{5})$'
    ON CONFLICT (symbol) DO NOTHING;
    """)


def downgrade():
    op.execute("""
    DROP TABLE IF EXISTS watchlist_item_group;
    DROP TABLE IF EXISTS watchlist_item;
    DROP TABLE IF EXISTS watchlist_group;
    """)

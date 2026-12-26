"""拆分 56 张独立强类型业务表、移除版本管理改用无 provider 主键直更、新增 sync_cursor 水位表与 realtime 实时任务组。"""

from alembic import op
from guanlan.collection.tables import (
    DATASET_TABLES,
    create_table_ddl,
    table_columns,
    table_name,
)

revision = "010"
down_revision = "009"


def upgrade():
    # 1. 新增独立高频「实时与盘中」计划任务组，避免与低频任务混跑
    op.execute("""
    INSERT INTO schedule_task(code,name,description,kind,network,enabled,schedule_type,schedule_config)
    VALUES (
      'realtime',
      '实时与盘中',
      '独立承载行情快照、热榜、市场汇总与汇率等高频实时数据，按日覆盖最新一条。',
      'collection',
      true,
      false,
      'interval',
      '{"every": 15, "unit": "minutes", "requests_per_minute": 60}'::jsonb
    )
    ON CONFLICT (code) DO NOTHING;

    UPDATE schedule_task
    SET description = '日线、指数、复权因子与分钟线等盘后量价采集。'
    WHERE code = 'prices';

    UPDATE schedule_task
    SET description = '利率曲线与宏观经济指标发布。'
    WHERE code = 'macro';

    -- 清理旧组配置中已迁移到 realtime 组的数据集，防止跨组校验冲突
    UPDATE schedule_task
    SET schedule_config = CASE
      WHEN (
        SELECT count(*)
        FROM jsonb_array_elements_text(schedule_config->'collection'->'datasets') d
        WHERE d NOT IN ('行情快照','热榜','市场汇总','汇率','交易时段状态','盘口档位','逐笔成交','集合竞价')
      ) = 0
      THEN schedule_config - 'collection'
      ELSE jsonb_set(
        schedule_config,
        '{collection,datasets}',
        (
          SELECT jsonb_agg(d)
          FROM jsonb_array_elements_text(schedule_config->'collection'->'datasets') d
          WHERE d NOT IN ('行情快照','热榜','市场汇总','汇率','交易时段状态','盘口档位','逐笔成交','集合竞价')
        )
      )
    END
    WHERE code IN ('prices', 'flows', 'macro')
      AND schedule_config ? 'collection'
      AND schedule_config->'collection' ? 'datasets';
    """)

    # 2. 新建统一增量水位表 sync_cursor
    op.execute("""
    CREATE TABLE IF NOT EXISTS sync_cursor (
      dataset text NOT NULL,
      market text NOT NULL,
      symbol text NOT NULL DEFAULT '',
      earliest_date date,
      latest_date date,
      last_synced_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (dataset, market, symbol)
    );
    """)

    # 3. 升级 daily_bar 为无版本、主键不含 provider 的 (symbol, day) 直接覆盖模式
    op.execute("""
    DROP VIEW IF EXISTS current_bar;

    DELETE FROM daily_bar a
    USING daily_bar b
    WHERE a.symbol = b.symbol
      AND a.day = b.day
      AND (a.fetched_at < b.fetched_at OR (a.fetched_at = b.fetched_at AND a.provider < b.provider));

    ALTER TABLE daily_bar DROP CONSTRAINT IF EXISTS daily_bar_pkey;
    ALTER TABLE daily_bar ADD PRIMARY KEY (symbol, day);

    CREATE VIEW current_bar AS
    SELECT * FROM daily_bar;
    """)

    # 4. 为其余 55 项数据集逐一建立独立强类型表，并迁移 collected 最新记录
    for ds in DATASET_TABLES:
        if ds == "日线":
            continue
        op.execute(create_table_ddl(ds))
        tbl = table_name(ds)
        cols = table_columns(ds)
        col_names = ", ".join(f'"{c}"' for c, _ in cols)
        known_keys = ", ".join(f"'{c}'" for c, _ in cols)
        select_exprs = []
        for col, pg_type in cols:
            if pg_type == "jsonb":
                select_exprs.append(f"c.body->'{col}'")
            elif pg_type == "text":
                select_exprs.append(f"NULLIF(c.body->>'{col}', '')")
            else:
                select_exprs.append(f"NULLIF(c.body->>'{col}', '')::{pg_type}")
        select_sql = ",\n          ".join(select_exprs)
        extra_sql = (
            f"c.body - ARRAY[{known_keys}]" if known_keys else "c.body"
        )
        op.execute(
            f"""
            INSERT INTO "{tbl}" (
              market, symbol, business_date, provider, identity_key, job_id, updated_at,
              {col_names}, extra
            )
            SELECT DISTINCT ON (c.market, c.identity_key)
              c.market, c.symbol, c.business_date, c.provider, c.identity_key, c.job_id, c.fetched_at,
              {select_sql},
              COALESCE({extra_sql}, '{{}}'::jsonb)
            FROM collected c
            WHERE c.dataset = '{ds}'
            ORDER BY c.market, c.identity_key, c.fetched_at DESC, c.revision DESC
            ON CONFLICT (market, identity_key) DO NOTHING;
            """
        )

    # 5. 移除旧统一宽表 collected
    op.execute("DROP TABLE IF EXISTS collected;")


def downgrade():
    op.execute("""
    CREATE TABLE IF NOT EXISTS collected (
      id bigserial PRIMARY KEY, dataset text NOT NULL, market text NOT NULL,
      symbol text NOT NULL, business_date date NOT NULL, provider text NOT NULL,
      identity_key text NOT NULL, revision integer NOT NULL,
      job_id bigint NOT NULL REFERENCES job(id), body jsonb NOT NULL,
      fetched_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE(dataset,market,provider,identity_key,revision)
    );
    CREATE INDEX IF NOT EXISTS collected_query ON collected(dataset,market,business_date DESC,symbol);
    """)
    for ds in DATASET_TABLES:
        if ds == "日线":
            continue
        op.execute(f'DROP TABLE IF EXISTS "{table_name(ds)}";')
    op.execute("DROP TABLE IF EXISTS sync_cursor;")
    op.execute("DELETE FROM schedule_task WHERE code = 'realtime';")
    op.execute("""
    DROP VIEW IF EXISTS current_bar;
    ALTER TABLE daily_bar DROP CONSTRAINT IF EXISTS daily_bar_pkey;
    ALTER TABLE daily_bar ADD PRIMARY KEY (symbol, day, provider, fetched_at);
    CREATE VIEW current_bar AS
    SELECT DISTINCT ON (symbol, day) *
    FROM daily_bar
    ORDER BY symbol, day DESC, fetched_at DESC;
    """)

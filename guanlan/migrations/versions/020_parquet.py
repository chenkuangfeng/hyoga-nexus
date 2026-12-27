"""将十项业务表转成空结构模板和事务文件清单。"""

from uuid import uuid4

from alembic import op
from guanlan.config import Settings
from guanlan.warehouse import TABLES, fields, publish, restore
from psycopg.rows import dict_row

revision = "020"
down_revision = "019"


def upgrade():
    """在同一个迁移事务中导出并校验原数据，发布失败时保留旧表。"""
    op.execute("""
    CREATE TABLE parquet_store(id text PRIMARY KEY CHECK(id ~ '^[0-9a-f]{32}$'));
    CREATE TABLE parquet_stats(dataset text PRIMARY KEY,inserted bigint NOT NULL,updated bigint NOT NULL);
    CREATE TABLE parquet_file(
      dataset text NOT NULL,symbol text NOT NULL,period date NOT NULL,
      file_id text UNIQUE NOT NULL CHECK(file_id ~ '^[0-9a-f]{32}$'),checksum text NOT NULL,records bigint NOT NULL,bytes bigint NOT NULL,
      latest date NOT NULL,modified timestamptz NOT NULL,PRIMARY KEY(dataset,symbol,period));
    CREATE FUNCTION parquet_changed() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP <> 'INSERT' THEN
        INSERT INTO pg_temp.changed_partition VALUES
        (TG_TABLE_NAME,OLD.symbol,date_trunc(TG_ARGV[1],(to_jsonb(OLD)->>TG_ARGV[0])::date)::date)
        ON CONFLICT DO NOTHING;
      END IF;
      IF TG_OP <> 'DELETE' THEN
        INSERT INTO pg_temp.changed_partition VALUES
        (TG_TABLE_NAME,NEW.symbol,date_trunc(TG_ARGV[1],(to_jsonb(NEW)->>TG_ARGV[0])::date)::date)
        ON CONFLICT DO NOTHING;
      END IF;
      RETURN NULL;
    END $$;
    """)
    key = uuid4().hex
    root = Settings().warehouse_dir.resolve() / key
    with op.get_bind().connection.driver_connection.cursor(row_factory=dict_row) as cur:
        cur.execute("INSERT INTO parquet_store VALUES(%s)", (key,))
        for table in sorted(TABLES):
            day, _, unit = fields(table)
            cur.execute(f'LOCK TABLE "{table}" IN ACCESS EXCLUSIVE MODE')
            cur.execute(
                f"""SELECT DISTINCT symbol,date_trunc('{unit}',{day})::date AS period FROM "{table}" """
            )
            for row in cur.fetchall():
                publish(cur, root, table, row["symbol"], row["period"], None)
            cur.execute(
                """INSERT INTO parquet_stats SELECT %s,coalesce(sum(records),0),0
                         FROM parquet_file WHERE dataset=%s""",
                (table, table),
            )
            cur.execute(f'TRUNCATE "{table}"')
            cur.execute(f'ALTER TABLE "{table}" RENAME TO "template_{table}"')


def downgrade():
    """将当前清单的文件还原至原始强类型表。"""
    with op.get_bind().connection.driver_connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT id FROM parquet_store")
        root = Settings().warehouse_dir.resolve() / cur.fetchone()["id"]
        for table in sorted(TABLES):
            cur.execute(f'ALTER TABLE "template_{table}" RENAME TO "{table}"')
            cur.execute("SELECT file_id FROM parquet_file WHERE dataset=%s", (table,))
            restore(cur, root, table, [r["file_id"] for r in cur.fetchall()])
    op.execute(
        "DROP FUNCTION parquet_changed(); DROP TABLE parquet_stats,parquet_file,parquet_store"
    )

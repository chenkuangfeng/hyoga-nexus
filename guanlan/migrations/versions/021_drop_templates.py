"""十项数据只允许通过文件仓库访问。禁止丢弃误写到空模板中的记录。"""

from alembic import op
from guanlan.collection.tables import DATASET_TABLES, create_table_ddl
from guanlan.warehouse import INITIAL_DATASETS as DATASETS

revision = "021"
down_revision = "020"
NAMES = {ds: DATASET_TABLES[ds] for ds in sorted(DATASETS)}


def upgrade():
    """锁定全部模板后再判空。非预期依赖交给 PostgreSQL 拒绝，不使用级联删除。"""
    db = op.get_bind()
    last = 0
    for table in NAMES.values():
        op.execute(f'LOCK TABLE "template_{table}" IN ACCESS EXCLUSIVE MODE')
        if db.exec_driver_sql(
            f'SELECT EXISTS(SELECT FROM "template_{table}")'
        ).scalar():
            raise RuntimeError(f"nonempty_template_{table}")
        if table != "daily_bar":
            last = max(
                last,
                db.exec_driver_sql(f'SELECT last_value FROM "{table}_id_seq"').scalar(),
            )
    op.execute("DROP VIEW IF EXISTS current_bar")
    for table in NAMES.values():
        op.execute(f'DROP TABLE "template_{table}"')
    op.execute("DROP FUNCTION parquet_changed()")
    op.execute(f"CREATE SEQUENCE parquet_record_id START WITH {last + 1}")


def downgrade():
    """重建 020 需要的空结构，序列不得重用已分配 ID。"""
    for ds, table in NAMES.items():
        if ds == "日线":
            op.execute("""CREATE TABLE daily_bar(
              symbol text NOT NULL,day date NOT NULL,fetched_at timestamptz NOT NULL,
              provider text NOT NULL,currency text NOT NULL,adjust text NOT NULL,
              opening numeric NOT NULL,high numeric NOT NULL,low numeric NOT NULL,closing numeric NOT NULL,
              job_id bigint NOT NULL REFERENCES job(id),previous_close numeric,raw_volume numeric,
              volume_unit text,volume numeric,amount numeric,turnover numeric,change numeric,
              change_pct numeric,amplitude numeric,reference_price numeric,turnover_basis text,
              PRIMARY KEY(symbol,day),CHECK(low>0 AND low<=least(opening,closing) AND high>=greatest(opening,closing)));
              CREATE INDEX daily_bar_day_symbol_idx ON daily_bar(day DESC,symbol);
              CREATE VIEW current_bar AS SELECT * FROM daily_bar""")
        else:
            op.execute(create_table_ddl(ds))
            op.execute(
                f"SELECT setval('{table}_id_seq',last_value) FROM parquet_record_id"
            )
        op.execute(f'ALTER TABLE "{table}" RENAME TO "template_{table}"')
    op.execute("DROP SEQUENCE parquet_record_id")
    op.execute("""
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

"""将估值、交易状态和评分全部转入年度文件，删除原表。"""

from alembic import op
from alembic.script import ScriptDirectory
from guanlan.collection.tables import create_table_ddl
from guanlan.config import Settings
from guanlan.warehouse import engine, fields
from psycopg.rows import dict_row

revision = "024"
down_revision = "023"
TABLES = ("valuation_daily", "security_status", "technical_score")


def _storage(cur):
    """沿用 020 的 COPY、行数校验及原子发布流程，排除并发文件回收。"""
    cur.execute(
        "SELECT id,pg_advisory_xact_lock_shared(7020,'parquet_store'::regclass::int) FROM parquet_store"
    )
    root = Settings().warehouse_dir.resolve() / cur.fetchone()["id"]
    return root, ScriptDirectory.from_config(op.get_context().config).get_revision(
        "020"
    ).module


def upgrade():
    """锁表后按年导出，任一分区失败则回滚整批清单与 DDL。"""
    op.execute(
        "LOCK TABLE valuation_daily,security_status,technical_score IN ACCESS EXCLUSIVE MODE"
    )
    with (
        op.get_bind().connection.driver_connection.cursor(row_factory=dict_row) as cur,
        engine() as con,
    ):
        root, storage = _storage(cur)
        for table in TABLES:
            day = fields(table)[0]
            cur.execute(
                f"SELECT DISTINCT symbol,date_trunc('year',{day})::date AS period FROM {table}"
            )
            for row in cur.fetchall():
                storage.publish(
                    cur, root, table, row["symbol"], row["period"], None, con
                )
            cur.execute(f"""SELECT count(*) AS n FROM {table}""")
            count = cur.fetchone()["n"]
            cur.execute(
                "SELECT coalesce(sum(records),0) AS n FROM parquet_file WHERE dataset=%s",
                (table,),
            )
            if cur.fetchone()["n"] != count:
                raise RuntimeError("parquet_row_count_mismatch")
            cur.execute("INSERT INTO parquet_stats VALUES (%s,%s,0)", (table, count))
            if table != "technical_score":
                cur.execute(
                    f"SELECT setval('parquet_record_id',greatest(last_value,(SELECT max(id) FROM {table}))) FROM parquet_record_id"
                )
    op.execute("DROP TABLE valuation_daily,security_status,technical_score")


def downgrade():
    """按有效清单恢复 023 的强类型表和序列。"""
    for dataset in ("估值", "交易状态"):
        op.execute(create_table_ddl(dataset))
    op.execute("""CREATE TABLE technical_score (
        symbol text NOT NULL, day date NOT NULL, version text NOT NULL REFERENCES score_rule,
        total double precision CHECK(total BETWEEN 0 AND 100), result jsonb NOT NULL,
        updated_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(symbol,version,day)
    );
    CREATE INDEX score_pool_day ON technical_score(version,day DESC,total DESC)""")
    with op.get_bind().connection.driver_connection.cursor(row_factory=dict_row) as cur:
        root, storage = _storage(cur)
        for table in TABLES:
            cur.execute(
                "SELECT file_id,records FROM parquet_file WHERE dataset=%s", (table,)
            )
            files = cur.fetchall()
            for i in range(0, len(files), 256):
                batch = files[i : i + 256]
                if storage.restore(
                    cur, root, table, [r["file_id"] for r in batch]
                ) != sum(r["records"] for r in batch):
                    raise RuntimeError("parquet_row_count_mismatch")
            if table != "technical_score":
                cur.execute(
                    f"SELECT setval('{table}_id_seq',last_value) FROM parquet_record_id"
                )
            cur.execute("DELETE FROM parquet_file WHERE dataset=%s", (table,))
            cur.execute("DELETE FROM parquet_stats WHERE dataset=%s", (table,))

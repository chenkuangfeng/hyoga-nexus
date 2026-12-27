"""将十项业务表转成空结构模板和事务文件清单。"""

import os
from contextlib import nullcontext
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from alembic import op
from guanlan.collection.tables import DATASET_TABLES
from guanlan.config import Settings
from guanlan.warehouse import INITIAL_DATASETS, engine, fields
from psycopg.rows import dict_row

TABLES = {DATASET_TABLES[name] for name in INITIAL_DATASETS}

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


def restore(cur, root: Path, table: str, files: list[str]) -> int:
    """只读取清单中的不可变文件。通过 CSV COPY 保留 NULL、空串、JSON 与时区。"""
    if not files:
        return 0
    with TemporaryDirectory() as tmp, engine() as con:
        csv = Path(tmp) / "rows.csv"
        paths = [str(root / table / f"{key}.parquet") for key in files]
        con.read_parquet(paths, hive_partitioning=False).write_csv(
            str(csv), header=False
        )
        with (
            csv.open("rb") as stream,
            cur.copy(f'COPY "{table}" FROM STDIN (FORMAT csv)') as copy,
        ):
            while chunk := stream.read(1024 * 1024):
                copy.write(chunk)
        return cur.rowcount


def publish(
    cur,
    root: Path,
    table: str,
    symbol: str,
    period,
    previous: str | None,
    connection=None,
) -> None:
    """替换一个分区。旧版本不匹配时拒绝提交，避免并发补采相互覆盖。"""
    day, stamp, unit = fields(table)
    args = (table, symbol, period)
    if previous:
        cur.execute(
            """DELETE FROM parquet_file WHERE dataset=%s AND symbol=%s AND period=%s
                       AND file_id=%s""",
            (*args, previous),
        )
        if cur.rowcount != 1:
            raise RuntimeError("parquet_partition_changed")
    where = f"""symbol=%s AND {day}>=%s AND {day}<%s::date + interval '1 {unit}'"""
    params = (symbol, period, period)
    cur.execute(
        f'SELECT count(*) n,max({day}) latest,max({stamp}) modified FROM "{table}" WHERE {where}',
        params,
    )
    stats = cur.fetchone()
    if not stats["n"]:
        return
    directory = root / table
    directory.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    final = directory / f"{key}.parquet"
    with (
        TemporaryDirectory(dir=directory) as tmp,
        nullcontext(connection) if connection is not None else engine() as con,
    ):
        csv = Path(tmp) / "rows.csv"
        part = Path(tmp) / "part.parquet"
        with (
            csv.open("wb") as stream,
            cur.copy(
                f'COPY (SELECT * FROM "{table}" WHERE {where} ORDER BY {day}) TO STDOUT (FORMAT csv, HEADER)',
                params,
            ) as copy,
        ):
            for block in copy:
                stream.write(block)
        cur.execute(
            """SELECT attname,typname FROM pg_attribute JOIN pg_type ON atttypid=pg_type.oid
                       WHERE attrelid=%s::regclass AND attnum>0 AND NOT attisdropped ORDER BY attnum""",
            (table,),
        )
        # PostgreSQL numeric 没有精度上限，按原始十进制文本往返，避免 DOUBLE 舍入。
        types = {
            r["attname"]: {
                "int8": "BIGINT",
                "bool": "BOOLEAN",
                "float8": "DOUBLE",
                "date": "DATE",
                "timestamptz": "TIMESTAMPTZ",
            }.get(r["typname"], "VARCHAR")
            for r in cur.fetchall()
        }
        con.read_csv(
            str(csv),
            header=True,
            columns=types,
            auto_detect=False,
            allow_quoted_nulls=False,
        ).write_parquet(str(part), compression="zstd")
        if con.read_parquet(str(part)).count("*").fetchone()[0] != stats["n"]:
            raise RuntimeError("parquet_row_count_mismatch")
        with part.open("rb+") as f:
            os.fsync(f.fileno())
            checksum = file_digest(f, "sha256").hexdigest()
        part.replace(final)
        if os.name == "posix":
            fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    cur.execute(
        """INSERT INTO parquet_file(dataset,symbol,period,file_id,records,bytes,latest,modified,checksum)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            *args,
            key,
            stats["n"],
            final.stat().st_size,
            stats["latest"],
            stats["modified"],
            checksum,
        ),
    )

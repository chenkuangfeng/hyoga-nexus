"""允许同一交易状态文件服务多个逐股分区。旧单股文件按需合并。"""

from alembic import op
from guanlan.config import Settings
from guanlan.warehouse import engine, write_file
from sqlalchemy import text

revision = "052"
down_revision = "051"


def upgrade():
    """其他数据集仍使用独占文件，保留逐股分区主键。"""
    op.execute("ALTER TABLE parquet_file DROP CONSTRAINT parquet_file_file_id_key")
    op.execute(
        "CREATE UNIQUE INDEX parquet_exclusive ON parquet_file(file_id) WHERE dataset <> 'security_status'"
    )
    op.execute(
        "CREATE INDEX parquet_status_id ON parquet_file(file_id) WHERE dataset='security_status'"
    )


def downgrade():
    """旧读取器按单股打开文件，回退前先拆分共享文件并重新核对行数。"""
    db = op.get_bind()
    db.execute(text("LOCK TABLE parquet_file IN ACCESS EXCLUSIVE MODE"))
    root = (
        Settings().warehouse_dir.resolve()
        / db.execute(text("SELECT id FROM parquet_store")).scalar_one()
        / "security_status"
    )
    groups = db.execute(
        text("""SELECT file_id,array_agg(symbol ORDER BY symbol),array_agg(records ORDER BY symbol)
        FROM parquet_file WHERE dataset='security_status' GROUP BY file_id HAVING count(*)>1""")
    )
    with engine() as con:
        for key, symbols, counts in groups:
            con.read_parquet(str(root / f"{key}.parquet")).create_view(
                "packed", replace=True
            )
            for symbol, count in zip(symbols, counts, strict=True):
                data = con.sql("SELECT * FROM packed WHERE symbol=?", params=[symbol])
                new, size, digest = write_file(con, root, data, count)
                db.execute(
                    text("""UPDATE parquet_file SET file_id=:new,bytes=:size,checksum=:digest
                    WHERE file_id=:key AND symbol=:symbol AND dataset='security_status'"""),
                    {
                        "new": new,
                        "size": size,
                        "digest": digest,
                        "key": key,
                        "symbol": symbol,
                    },
                )
    op.execute("DROP INDEX parquet_status_id")
    op.execute("DROP INDEX parquet_exclusive")
    op.execute(
        "ALTER TABLE parquet_file ADD CONSTRAINT parquet_file_file_id_key UNIQUE(file_id)"
    )

"""年度日线和停牌覆盖随文件清单一起替换，旧文件按需建立索引。"""

from alembic import op

revision = "054"
down_revision = "053"


def upgrade():
    op.execute("ALTER TABLE parquet_file ADD COLUMN covered_days bytea")


def downgrade():
    op.execute("ALTER TABLE parquet_file DROP COLUMN covered_days")

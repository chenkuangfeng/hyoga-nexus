"""同花顺板块观测和行情独立入库，不改动东财历史或订阅。"""

from alembic import op
from guanlan.collection.public_catalog import THS_DATASETS
from guanlan.collection.tables import create_table_ddl

revision = "048"
down_revision = "047"


def upgrade():
    """兼容从空库启动时由 014 创建的公开表。"""
    for name in THS_DATASETS:
        op.execute(create_table_ddl(name))


def downgrade():
    """保留原始数据，旧版本不再注册这些表。"""

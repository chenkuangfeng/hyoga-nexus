"""同花顺板块观测和行情独立入库，不改动东财历史或订阅。"""

from alembic import op
from guanlan.collection.public_catalog import THS_DATASETS
from guanlan.collection.tables import create_table_ddl

revision = "048"
down_revision = "047"


def upgrade():
    """兼容从空库启动时由 014 创建的公开表。"""
    for kind in ("industry","concept"):
        op.execute(f"""CREATE TABLE IF NOT EXISTS public_ths_{kind}_members (
            id bigserial PRIMARY KEY, market text NOT NULL, symbol text NOT NULL DEFAULT '',
            business_date date NOT NULL, provider text NOT NULL, identity_key text NOT NULL,
            job_id bigint NOT NULL REFERENCES job(id),updated_at timestamptz DEFAULT clock_timestamp(),
            trade_date date,subject text,record_id text,board_code text,quote_code text,
            stock_code text,name text,latest numeric,change_pct numeric,extra jsonb DEFAULT '{{}}',
            UNIQUE(market,identity_key))""")
    for name in THS_DATASETS:
        op.execute(create_table_ddl(name))


def downgrade():
    """保留原始数据，旧版本不再注册这些表。"""

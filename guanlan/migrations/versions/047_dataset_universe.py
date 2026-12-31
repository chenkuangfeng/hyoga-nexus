"""上榜窗口由各采集规则和量化数据集独立维护。"""

from alembic import op

revision = "047"
down_revision = "046"


def upgrade():
    """移除全局上榜窗口，未设置的采集规则采用五个交易日。"""
    op.execute("ALTER TABLE collection_settings DROP COLUMN dragon_days")


def downgrade():
    """恢复全局默认值。"""
    op.execute(
        "ALTER TABLE collection_settings ADD COLUMN dragon_days integer NOT NULL DEFAULT 5 CHECK(dragon_days>0)"
    )

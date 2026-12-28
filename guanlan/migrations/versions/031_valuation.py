"""个人估值场景按内容保存，回看不重复计算。"""

from alembic import op

revision = "031"
down_revision = "030"


def upgrade():
    """相同标的、输入与模型结果只保存一次。"""
    op.execute("""
        CREATE TABLE valuation_snapshot (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            symbol text NOT NULL,
            digest text NOT NULL,
            payload jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE(symbol,digest)
        );
        CREATE INDEX valuation_history ON valuation_snapshot(symbol,id DESC);
    """)


def downgrade():
    """移除用户保存的情景，保留原始行情与财报。"""
    op.execute("DROP TABLE valuation_snapshot")

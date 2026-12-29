"""龙虎榜每日研究快照与独立结算。"""

from alembic import op

revision = "033"
down_revision = "032"


def upgrade() -> None:
    """同一市场同一日各时点最多发布一次。"""
    op.execute("""CREATE TABLE dragon_alias (
        code text NOT NULL, since date NOT NULL, until_day date NOT NULL,
        label text NOT NULL, evidence text NOT NULL, confidence integer NOT NULL,
        updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        CHECK (since<=until_day AND confidence BETWEEN 0 AND 100),
        PRIMARY KEY(code,since))""")
    op.execute("""CREATE TABLE dragon_report (
        market text NOT NULL, day date NOT NULL, edition text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        payload jsonb NOT NULL, settlement jsonb, auction jsonb,
        PRIMARY KEY(market,day,edition))""")


def downgrade() -> None:
    """回退时移除专题数据。"""
    op.execute("DROP TABLE dragon_report")
    op.execute("DROP TABLE dragon_alias")

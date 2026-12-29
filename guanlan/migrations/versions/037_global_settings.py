"""全局股票池交易日窗口，旧计划保留名单组成。"""

from alembic import op

revision = "037"
down_revision = "036"


def upgrade():
    """全部计划共享一组窗口，不改写历史计划和任务。"""
    op.execute("""CREATE TABLE collection_settings(
        singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
        dragon_days integer NOT NULL CHECK(dragon_days > 0),
        pick_days integer NOT NULL CHECK(pick_days > 0));
        INSERT INTO collection_settings(dragon_days,pick_days) VALUES (5,5)""")


def downgrade():
    """回退到逐项配置。"""
    op.execute("DROP TABLE collection_settings")

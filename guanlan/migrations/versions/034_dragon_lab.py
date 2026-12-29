"""按市场和研究日期保存独立的因子消融实验。"""

from alembic import op

revision = "034"
down_revision = "033"


def upgrade() -> None:
    """实验仅追加，保留训练版本和每折实际样本边界。"""
    op.execute("""CREATE TABLE dragon_experiment(
        id bigserial PRIMARY KEY,market text NOT NULL, day date NOT NULL,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),result jsonb NOT NULL)""")
    op.execute(
        "CREATE INDEX dragon_experiment_lookup ON dragon_experiment(market,day,id DESC)"
    )


def downgrade() -> None:
    """不影响报告和结算。"""
    op.execute("DROP TABLE dragon_experiment")

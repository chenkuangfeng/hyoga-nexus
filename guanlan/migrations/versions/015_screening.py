"""个人库仅存筛选条件，不持久化自选结果。"""

from alembic import op

revision = "015"
down_revision = "014"


def upgrade():
    """名称唯一，策略修改时间用于最近使用顺序。"""
    op.execute("""CREATE TABLE screen_strategy(
        id bigserial PRIMARY KEY, name text UNIQUE NOT NULL,
        pinned boolean NOT NULL DEFAULT false, spec jsonb NOT NULL,
        updated_at timestamptz NOT NULL DEFAULT now())""")


def downgrade():
    """仅移除筛选策略。"""
    op.execute("DROP TABLE screen_strategy")

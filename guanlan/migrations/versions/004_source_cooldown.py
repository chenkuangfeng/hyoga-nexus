"""同一供应商跨任务共享冷却截止时间。"""

from alembic import op

revision = "004"
down_revision = "003"


def upgrade():
    op.execute("""
        CREATE TABLE source_cooldown (
            vendor text PRIMARY KEY,
            retry_at timestamptz NOT NULL
        )
    """)


def downgrade():
    op.execute("DROP TABLE source_cooldown")

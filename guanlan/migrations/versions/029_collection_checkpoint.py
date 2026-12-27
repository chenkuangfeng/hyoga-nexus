"""未完成计划的事务级续采记录，不保存响应正文。"""

from alembic import op

revision = "029"
down_revision = "028"


def upgrade():
    op.execute("""
        CREATE TABLE collection_checkpoint (
            schedule_code text NOT NULL,
            scope text NOT NULL,
            unit_key text NOT NULL,
            symbol text NOT NULL,
            provider text NOT NULL,
            job_id bigint NOT NULL REFERENCES job(id) ON DELETE CASCADE,
            PRIMARY KEY (schedule_code, unit_key)
        )
    """)


def downgrade():
    op.execute("DROP TABLE collection_checkpoint")

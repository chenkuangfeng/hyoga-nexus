"""保存移出自选的关注信息，不改变当前自选和历史行情。"""

from alembic import op

revision = "016"
down_revision = "015"


def upgrade():
    """分组仅存 ID，恢复时过滤已删除的分组。"""
    op.execute("""CREATE TABLE watchlist_archive (
        LIKE watchlist_item INCLUDING CONSTRAINTS,
        PRIMARY KEY(symbol),
        group_ids bigint[] NOT NULL,
        archived_at timestamptz NOT NULL DEFAULT clock_timestamp()
    )""")


def downgrade():
    """拒绝静默丢弃归档，降级前需先恢复自选。"""
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT FROM watchlist_archive) THEN
            RAISE EXCEPTION 'Restore archived stocks before downgrade';
        END IF;
    END $$""")
    op.execute("DROP TABLE watchlist_archive")

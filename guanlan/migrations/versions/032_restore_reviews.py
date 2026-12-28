"""兼容曾将采集断点迁移登记为 029 的数据库。"""

from alembic import op
from sqlalchemy import inspect

revision = "032"
down_revision = "031"


def upgrade() -> None:
    """旧 029 跳过了复盘建表。仅在整组表缺失时重放建表操作。"""
    required = {
        "review_snapshot",
        "review_pending",
        "review_record",
        "review_case",
        "review_alert",
    }
    missing = required.difference(inspect(op.get_bind()).get_table_names())
    if not missing:
        return
    if missing != required:
        raise RuntimeError(f"复盘表不完整，请检查数据库，缺少 {sorted(missing)}")
    op.get_context().script.get_revision("029").module.upgrade()


def downgrade() -> None:
    """031 已包含复盘表，回退时保留个人数据。"""

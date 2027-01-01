"""交易状态按证券和自然年独占文件，沿用 052 已有的逆向拆分与校验。"""

from alembic import context

revision = "053"
down_revision = "052"


def upgrade():
    """锁定清单，拆分旧共享文件，恢复 file_id 唯一约束。"""
    context.script.get_revision(down_revision).module.downgrade()


def downgrade():
    """恢复允许共享的索引，052 可以直接读取单股文件。"""
    context.script.get_revision(down_revision).module.upgrade()

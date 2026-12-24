"""个人工作区文件偏好与保存来源。"""
from alembic import op
import sqlalchemy as sa

revision = "e87ad051a009"
down_revision = "d76e83d910bf"
branch_labels = depends_on = None


def upgrade() -> None:
    """独立副本不能随来源产物级联删除。"""
    if sa.inspect(op.get_bind()).has_table("workspace_files"):
        return
    op.create_table("workspace_files",
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("path_key", sa.String(64), primary_key=True),
        sa.Column("path", sa.String(1024), nullable=False),
        sa.Column("favorite", sa.Boolean(), nullable=False),
        sa.Column("visited", sa.DateTime(timezone=True)),
        sa.Column("artifact_id", sa.Uuid()),
        sa.Column("revision", sa.String(64)))


def downgrade() -> None:
    """仅删除文件偏好与关联，保留工作区文件。"""
    op.drop_table("workspace_files")

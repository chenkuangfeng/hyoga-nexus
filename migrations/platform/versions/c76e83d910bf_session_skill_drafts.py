"""为同名技能草稿增加独立标识，原有草稿保持可预览和保存。"""
from alembic import op
import sqlalchemy as sa

revision = "c76e83d910bf"
down_revision = "b2c3d4e5f6a7"
branch_labels = depends_on = None
keys = ["tenant_id", "agent_id", "owner_user_id", "name"]


def _primary_key() -> str:
    return sa.inspect(op.get_bind()).get_pk_constraint("skill_drafts")["name"] or "pk_skill_drafts"


def upgrade() -> None:
    """仅扩展主键，不删除已有用户草稿。"""
    name = _primary_key()
    with op.batch_alter_table("skill_drafts", naming_convention={"pk": "pk_%(table_name)s"}) as batch:
        batch.add_column(sa.Column("draft_id", sa.String(36), nullable=False, server_default=""))
        batch.drop_constraint(name, type_="primary")
        batch.create_primary_key(name, [*keys, "draft_id"])


def downgrade() -> None:
    """旧主键不能容纳同名草稿，存在冲突时拒绝有损回退。"""
    if op.get_bind().execute(sa.text(
        "SELECT 1 FROM skill_drafts GROUP BY tenant_id, agent_id, owner_user_id, name HAVING count(*) > 1"
    )).first():
        raise RuntimeError("Resolve duplicate skill drafts before downgrade")
    name = _primary_key()
    with op.batch_alter_table("skill_drafts", naming_convention={"pk": "pk_%(table_name)s"}) as batch:
        batch.drop_constraint(name, type_="primary")
        batch.drop_column("draft_id")
        batch.create_primary_key(name, keys)

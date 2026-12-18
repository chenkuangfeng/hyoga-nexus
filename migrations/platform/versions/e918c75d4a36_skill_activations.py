"""个人技能按智能体启用。缺省仅来源智能体可用。"""
from alembic import op
import sqlalchemy as sa

revision = "e918c75d4a36"
down_revision = "d4f6a8c0b2e1"
branch_labels = depends_on = None


def upgrade():
    op.create_table("skill_activations",
        sa.Column("skill_id", sa.Uuid(), sa.ForeignKey("skills.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("agent_id", sa.Uuid(), sa.ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False))


def downgrade():
    op.drop_table("skill_activations")

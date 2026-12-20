"""会话回收保留定时任务，与 CronJobRecord 的可空会话引用一致。"""
from alembic import op
import sqlalchemy as sa

revision = "d76e83d910bf"
down_revision = "c76e83d910bf"
branch_labels = depends_on = None


def _replace(ondelete: str) -> None:
    key = next(fk for fk in sa.inspect(op.get_bind()).get_foreign_keys("cron_jobs")
               if fk["constrained_columns"] == ["session_id"] and fk["referred_table"] == "sessions")
    if key["options"].get("ondelete") == ondelete:
        return
    convention = {"fk": "fk_%(table_name)s_%(column_0_name)s"}
    name = key["name"] or "fk_cron_jobs_session_id"
    with op.batch_alter_table("cron_jobs", naming_convention=convention) as batch:
        batch.drop_constraint(name, type_="foreignkey")
        batch.create_foreign_key(name, "sessions", ["session_id"], ["id"], ondelete=ondelete)


def upgrade() -> None:
    """删除会话后任务仍由任务所有者管理。"""
    _replace("SET NULL")


def downgrade() -> None:
    """恢复旧数据库的级联关系，保留现有记录。"""
    _replace("CASCADE")

"""下线龙虎榜研究计划，保留榜单、席位、历史报告和实验。"""

from alembic import op

revision = "046"
down_revision = "045"


def upgrade() -> None:
    """只移除停用计划的运行日志和配置。"""
    op.execute("DROP TABLE dragon_run, dragon_schedule")


def downgrade() -> None:
    """旧版本需要两个计划定义，回退时均保持停用，不重建旧运行记录。"""
    op.execute("""CREATE TABLE dragon_schedule(
        code text PRIMARY KEY, enabled boolean NOT NULL, options jsonb NOT NULL);
        INSERT INTO dragon_schedule VALUES
          ('daily',false,'{"auction": true,"supplement": true}'),
          ('evaluation',false,'{"weekday": 5,"at":"02:00","omit":"A"}');
        CREATE TABLE dragon_run(
            code text REFERENCES dragon_schedule, slot text, market text,
            state text NOT NULL, detail text NOT NULL, updated_at timestamptz DEFAULT now(),
            PRIMARY KEY(code,slot,market));""")

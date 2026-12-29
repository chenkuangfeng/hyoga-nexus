"""独立的研究定时设置与运行记录。"""

from alembic import op

revision = "035"
down_revision = "034"


def upgrade():
    """保留原每日任务，较重的滚动实验默认关闭。"""
    op.execute("""CREATE TABLE dragon_schedule(
        code text PRIMARY KEY, enabled boolean NOT NULL, options jsonb NOT NULL);
        INSERT INTO dragon_schedule VALUES
          ('daily',true,'{"auction": true,"supplement": true}'),
          ('evaluation',false,'{"weekday": 5,"at":"02:00","omit":"A"}');
        CREATE TABLE dragon_run(
            code text REFERENCES dragon_schedule, slot text, market text,
            state text NOT NULL, detail text NOT NULL, updated_at timestamptz DEFAULT now(),
            PRIMARY KEY(code,slot,market));""")


def downgrade():
    """报告与实验仍保留。"""
    op.execute("DROP TABLE dragon_run,dragon_schedule")

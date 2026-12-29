"""统一采集时钟，已有授权保存在原执行器上。"""

from alembic import op

revision = "036"
down_revision = "035"


def upgrade():
    """尚未接管的计划沿用原频率，新安装不启用联网采集。"""
    op.execute(
        "CREATE TABLE dragon_follow(code text PRIMARY KEY, added_at timestamptz NOT NULL DEFAULT now())"
    )
    op.execute("""CREATE TABLE collection_plan(
        code text PRIMARY KEY, managed boolean NOT NULL DEFAULT false,
        enabled boolean NOT NULL DEFAULT false, schedule_type text NOT NULL,
        config jsonb NOT NULL, next_run_at timestamptz, last_run_at timestamptz,
        extra_slot text, revision integer NOT NULL DEFAULT 0);
        INSERT INTO collection_plan(code,schedule_type,config) VALUES
        ('base','daily',jsonb_build_object('time','07:00','weekdays_only',false)),
        ('live','cron',jsonb_build_object('expression','*/5 9-11,13-15 * * 1-5')),
        ('close','daily',jsonb_build_object('time','16:00','weekdays_only',true)),
        ('capital','daily',jsonb_build_object('time','17:00','weekdays_only',true)),
        ('finance','daily',jsonb_build_object('time','20:00','weekdays_only',false)),
        ('other','daily',jsonb_build_object('time','21:00','weekdays_only',false))""")
    op.execute("CREATE INDEX job_plan_lookup ON job ((payload->>'plan_code'),id DESC)")


def downgrade():
    """移除统一时钟，保留底层授权与日志。"""
    op.execute(
        "DROP TABLE dragon_follow; DROP INDEX job_plan_lookup; DROP TABLE collection_plan"
    )

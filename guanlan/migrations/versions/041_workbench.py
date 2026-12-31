"""独立工作台版本、流程队列、有效发布和综合评分。"""

from alembic import op

revision = "041"
down_revision = "040"


def upgrade():
    """旧规则、模型和榜单原样保留，默认没有活动计划。"""
    op.execute("""
    CREATE TABLE pick_plan(id bigserial PRIMARY KEY, spec jsonb NOT NULL,
        active boolean NOT NULL DEFAULT false, created_at timestamptz DEFAULT now());
    CREATE UNIQUE INDEX pick_auto ON pick_plan(active) WHERE active;
    CREATE TABLE work_run(id bigserial PRIMARY KEY, kind text NOT NULL, day date NOT NULL,
        spec jsonb NOT NULL, state text NOT NULL DEFAULT 'queued', result jsonb,
        problem text, created_at timestamptz DEFAULT now(), scheduled bigint REFERENCES pick_plan,
        retry_at timestamptz, UNIQUE(scheduled,day));
    CREATE UNIQUE INDEX work_running ON work_run(kind,day,md5(spec::text))
        WHERE state IN ('queued','running');
    CREATE TABLE pick_release(id bigint PRIMARY KEY REFERENCES work_run,
        day date NOT NULL, run_id bigint REFERENCES selection_run, active boolean DEFAULT true,
        published_at timestamptz DEFAULT clock_timestamp());
    CREATE UNIQUE INDEX pick_day ON pick_release(day) WHERE active;
    CREATE TABLE composite_score(symbol text, day date, version text, digest text,
        detail jsonb NOT NULL, created_at timestamptz DEFAULT clock_timestamp(),
        PRIMARY KEY(symbol,day,version,digest));
    """)


def downgrade():
    """仅清理本次新建记录。"""
    op.execute("DROP TABLE composite_score,pick_release,work_run,pick_plan")

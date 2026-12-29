"""智能选股实验配置、不可变清单与独立到期观测。"""

from alembic import op

revision = "038"
down_revision = "037"


def upgrade():
    """单用户工作台只有一份活动设置，历史运行保留实际使用的参数。"""
    op.execute("""
    CREATE TABLE selection_settings(
      singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
      spec jsonb NOT NULL DEFAULT '{}', diagnostic text, attempted_at timestamptz);
    INSERT INTO selection_settings DEFAULT VALUES;
    CREATE TABLE selection_run(
      id bigserial PRIMARY KEY, day date NOT NULL, created_at timestamptz DEFAULT now() NOT NULL,
      digest text UNIQUE NOT NULL, report jsonb NOT NULL);
    CREATE INDEX selection_day ON selection_run(day DESC,id DESC);
    CREATE TABLE selection_outcome(
      run_id bigint REFERENCES selection_run ON DELETE CASCADE,
      horizon int NOT NULL, target date NOT NULL, returns jsonb NOT NULL,
      PRIMARY KEY(run_id,horizon));
    """)


def downgrade():
    """仅移除智能选股实验记录。"""
    op.execute("DROP TABLE selection_outcome,selection_run,selection_settings")

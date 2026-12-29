"""研究队列、实验结果和待审策略。"""

from alembic import op

revision = "039"
down_revision = "038"


def upgrade():
    """使用现有个人数据库隔离任务，重启后由事务锁恢复。"""
    op.execute("""CREATE TABLE quant_experiment(
      id bigserial PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT now(),
      request jsonb NOT NULL, state text NOT NULL DEFAULT 'queued',
      result jsonb, error text, finished_at timestamptz,
      CHECK(state IN ('queued','running','done','error','cancelled')));
    CREATE INDEX quant_pending ON quant_experiment(id) WHERE state IN ('queued','running');
    """)


def downgrade():
    """不修改选股和龙虎榜数据。"""
    op.execute("DROP TABLE quant_experiment")

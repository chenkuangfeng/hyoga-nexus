"""研究方案和场景独立于业务设置，清理旧量化实验及模型。"""

from alembic import op

revision = "043"
down_revision = "042"


def upgrade():
    """方案按名称更新，已提交实验保留完整快照。"""
    op.execute("TRUNCATE quant_oos,quant_release,quant_model,quant_experiment")
    op.execute("UPDATE pick_plan SET active=false WHERE active")
    op.execute(
        """CREATE UNIQUE INDEX quant_daily_signal ON quant_experiment ((request->'params'->>'version'),(request->'params'->>'end')) WHERE request ? 'scheduled'"""
    )
    op.execute("""CREATE TABLE quant_plan(
        name text PRIMARY KEY, params jsonb NOT NULL, interval_days int NOT NULL,
        next_run date, updated_at timestamptz DEFAULT now());
        CREATE TABLE quant_scene(
        name text PRIMARY KEY, scope text NOT NULL, contract jsonb NOT NULL,
        topk int NOT NULL, automatic boolean NOT NULL DEFAULT false, updated_at timestamptz DEFAULT now());""")


def downgrade():
    """仅撤销新配置表，无法恢复旧实验。"""
    op.execute("DROP INDEX quant_daily_signal; DROP TABLE quant_scene,quant_plan")

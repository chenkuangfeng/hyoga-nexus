"""安全模型产物、版本切换记录与按证券隔离的历史样本外预测。"""

from alembic import op

revision = "040"
down_revision = "039"


def upgrade():
    """发布时保留历史，切换通用模型自动停用其旧修正。"""
    op.execute("""CREATE TABLE quant_model(
        id bigint PRIMARY KEY REFERENCES quant_experiment(id),
        scope text NOT NULL, parent bigint REFERENCES quant_model(id),
        through date NOT NULL, artifact jsonb NOT NULL, digest text NOT NULL,
        active boolean NOT NULL DEFAULT false);
        CREATE UNIQUE INDEX quant_active ON quant_model(scope) WHERE active;
        CREATE TABLE quant_release(
          id bigserial PRIMARY KEY,model_id bigint REFERENCES quant_model(id),
          enabled boolean NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
        CREATE TABLE quant_oos(
          model_id bigint REFERENCES quant_model(id),symbol text NOT NULL,
          samples jsonb NOT NULL, PRIMARY KEY(model_id,symbol));
    """)


def downgrade():
    """退回纯规则研究。"""
    op.execute("DROP TABLE quant_oos,quant_release,quant_model")

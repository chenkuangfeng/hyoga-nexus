"""智能体研究令牌与探针隔离，重试键仅在同一凭据内有效。"""

from alembic import op

revision = "045"
down_revision = "044"


def upgrade():
    op.execute("""ALTER TABLE access_key DROP CONSTRAINT access_key_scope_check,
    ADD CONSTRAINT access_key_scope_check CHECK(scope IN ('browser','probe','quant'));
    CREATE TABLE quant_agent_job(
      owner_digest text NOT NULL, request_id text NOT NULL, job bigint NOT NULL REFERENCES quant_experiment(id) ON DELETE CASCADE,
      parameters jsonb NOT NULL, PRIMARY KEY(owner_digest,request_id), UNIQUE(job));""")


def downgrade():
    op.execute("""DROP TABLE quant_agent_job;
    DELETE FROM access_key WHERE scope='quant';
    ALTER TABLE access_key DROP CONSTRAINT access_key_scope_check,
    ADD CONSTRAINT access_key_scope_check CHECK(scope IN ('browser','probe'));""")

"""量化研究对象只追加版本，自动订阅固定版本。"""

from alembic import op

revision = "044"
down_revision = "043"


def upgrade():
    op.execute("""CREATE TABLE quant_recipe(
        id bigserial PRIMARY KEY, name text NOT NULL, kind text NOT NULL,
        body jsonb NOT NULL, automatic boolean NOT NULL DEFAULT false,
        created_at timestamptz NOT NULL DEFAULT now());
        CREATE UNIQUE INDEX quant_auto_pick ON quant_experiment
        ((request->'params'->>'recipe_id'),(request->'params'->>'end'))
        WHERE request ? 'auto_pick'""")


def downgrade():
    op.execute("DROP INDEX quant_auto_pick; DROP TABLE quant_recipe")

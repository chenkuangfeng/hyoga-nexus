"""个人工作台，单一所有者，任务输入与输出均为不可变快照。"""

from alembic import op

revision = "001"
down_revision = None


def upgrade():
    op.execute("""
    CREATE TABLE owner_account (
      singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton), password_hash text NOT NULL
    );
    CREATE TABLE access_key (
      digest text PRIMARY KEY, scope text NOT NULL CHECK(scope IN ('browser','probe')),
      expires timestamptz NOT NULL
    );
    CREATE TABLE provider_secret (
      name text PRIMARY KEY, encrypted bytea NOT NULL
    );
    CREATE TABLE audit (
      id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), action text NOT NULL
    );
    CREATE TABLE pool (
      id bigserial PRIMARY KEY, name text UNIQUE NOT NULL,
      mode text NOT NULL CHECK(mode IN ('deep','light')), symbols jsonb NOT NULL
    );
    CREATE TABLE job (
      id bigserial PRIMARY KEY, request_key text UNIQUE NOT NULL,
      created timestamptz NOT NULL DEFAULT now(), state text NOT NULL DEFAULT 'queued'
        CHECK(state IN ('queued','running','succeeded','failed','cancelled')),
      generation integer NOT NULL DEFAULT 0, lease_until timestamptz,
      progress integer NOT NULL DEFAULT 0 CHECK(progress BETWEEN 0 AND 100),
      payload jsonb NOT NULL, result jsonb, error text
    );
    CREATE INDEX job_pending ON job(id) WHERE state IN ('queued','running');
    """)


def downgrade():
    for table in (
        "job",
        "pool",
        "audit",
        "provider_secret",
        "access_key",
        "owner_account",
    ):
        op.drop_table(table)

"""清单级日线同步与不可变价格修订。"""

from alembic import op

revision = "002"
down_revision = "001"


def upgrade():
    op.execute("""
    ALTER TABLE owner_account ADD COLUMN daily_sync boolean NOT NULL DEFAULT false;
    ALTER TABLE job ADD COLUMN kind text NOT NULL DEFAULT 'preview';
    ALTER TABLE job DROP CONSTRAINT job_state_check;
    ALTER TABLE job ADD CONSTRAINT job_state_check CHECK(state IN ('queued','running','succeeded','failed','cancelled','partial'));
    CREATE UNIQUE INDEX one_active_sync ON job(kind) WHERE kind='daily' AND state IN ('queued','running');
    CREATE TABLE daily_bar (
      symbol text NOT NULL, day date NOT NULL, fetched_at timestamptz NOT NULL,
      provider text NOT NULL, currency text NOT NULL, adjust text NOT NULL,
      opening numeric NOT NULL, high numeric NOT NULL, low numeric NOT NULL, closing numeric NOT NULL,
      job_id bigint NOT NULL REFERENCES job(id),
      PRIMARY KEY(symbol,day,fetched_at),
      CHECK(low>0 AND low<=least(opening,closing) AND high>=greatest(opening,closing))
    );
    CREATE VIEW current_bar AS SELECT DISTINCT ON (symbol,day) *
        FROM daily_bar ORDER BY symbol,day DESC,fetched_at DESC;
    CREATE TABLE daily_source (
      symbol text PRIMARY KEY, name text NOT NULL, checked_at timestamptz NOT NULL,
      requested_from date NOT NULL
    );
    """)


def downgrade():
    op.execute("""
    DROP TABLE daily_source;
    DROP VIEW current_bar;
    DROP TABLE daily_bar;
    DROP INDEX one_active_sync;
    UPDATE job SET state='failed' WHERE state='partial';
    ALTER TABLE job DROP CONSTRAINT job_state_check;
    ALTER TABLE job ADD CONSTRAINT job_state_check CHECK(state IN ('queued','running','succeeded','failed','cancelled'));
    ALTER TABLE job DROP COLUMN kind;
    ALTER TABLE owner_account DROP COLUMN daily_sync;
    """)

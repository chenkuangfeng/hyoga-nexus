"""个人盘后复盘版本、研究记录、站内提醒与独立揭晓状态。"""

from alembic import op

revision = "029"
down_revision = "028"


def upgrade():
    """同日同范围保留各次不同输入的冻结结果，历史记录只追加。"""
    op.execute("""
    CREATE TABLE review_snapshot (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        market text NOT NULL, day date NOT NULL, scope text NOT NULL,
        digest text NOT NULL, payload jsonb NOT NULL,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        UNIQUE(market,day,scope,digest)
    );
    CREATE TABLE review_pending (
        market text NOT NULL, day date NOT NULL,
        updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(market,day)
    );
    CREATE TABLE review_record (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        kind text NOT NULL, label text NOT NULL, payload jsonb NOT NULL,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp()
    );
    CREATE INDEX review_record_lookup ON review_record(kind,label,id DESC);
    CREATE TABLE review_case (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        snapshot_id bigint NOT NULL REFERENCES review_snapshot,
        judgment text NOT NULL, symbols text[] NOT NULL, criteria jsonb NOT NULL,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        revealed_at timestamptz, outcome jsonb
    );
    CREATE TABLE review_alert (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        snapshot_id bigint NOT NULL REFERENCES review_snapshot,
        event_key text UNIQUE NOT NULL, message text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp()
    );
    """)


def downgrade():
    """回退仅删除本迁移的个人研究数据。"""
    op.execute("DROP TABLE review_pending,review_alert,review_case,review_record,review_snapshot")

"""独立原件、页内块及按证券和来源授权的文档版本。"""

from alembic import op

revision = "030"
down_revision = "029"


def upgrade():
    """仅原件和解析结果共享，文档版本负责所有权和引用定位。"""
    op.execute("""
    CREATE TABLE pdf_object (
        digest text PRIMARY KEY, payload bytea NOT NULL, pages int,
        status text NOT NULL CHECK (status IN ('ready','pending','partial'))
    );
    CREATE TABLE pdf_passage (
        digest text NOT NULL REFERENCES pdf_object ON DELETE CASCADE,
        page_no int NOT NULL, part int NOT NULL, passage text NOT NULL,
        PRIMARY KEY(digest,page_no,part)
    );
    CREATE TABLE pdf_version (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        symbol text NOT NULL, provider text NOT NULL, source_id text NOT NULL,
        digest text NOT NULL REFERENCES pdf_object, published date NOT NULL,
        metadata jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp()
    );
    CREATE INDEX pdf_history ON pdf_version(symbol,provider,source_id,id DESC);
    CREATE INDEX pdf_refs ON pdf_version(digest);
    """)


def downgrade():
    """移除原文库，不影响来源索引。"""
    op.execute("DROP TABLE pdf_version,pdf_passage,pdf_object")

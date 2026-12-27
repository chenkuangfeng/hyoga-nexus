"""逐证券记录显式纳入共享范围的扩展数据集。"""

from alembic import op

revision = "019"
down_revision = "018"


def upgrade():
    op.execute("""CREATE TABLE shared_dataset (
        symbol text NOT NULL REFERENCES shared_security(symbol),
        dataset text NOT NULL, PRIMARY KEY(symbol,dataset))""")


def downgrade():
    op.execute("DROP TABLE shared_dataset")

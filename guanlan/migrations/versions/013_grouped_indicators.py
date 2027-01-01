"""统一七组计划，保留旧配置和历史事实供离线归档。"""

from alembic import op
from guanlan.collection.public_catalog import TABLES
from guanlan.collection.tables import DATASET_TABLES, create_table_ddl

revision = "013"
down_revision = "012"


def upgrade():
    """旧订阅不再派发；沿用已停用的来源，原有计划与自选保持不变。"""
    op.execute("""
        UPDATE job SET state='cancelled',generation=generation+1,lease_until=NULL,
            finished_at=now(),error='scope_changed'
        WHERE state IN ('queued','running') AND payload ? 'research';
        DROP INDEX research_jobs;
        CREATE TABLE collection_sources (
            singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
            options jsonb NOT NULL
        );
        INSERT INTO collection_sources(options)
        SELECT jsonb_build_object('disabled',COALESCE(options->'disabled','[]'::jsonb))
        FROM research_control;
    """)
    # 从空库安装时 010 已按当前字典建表；既有部署需要在此补齐。
    for dataset in ("技术指标", "筹码分布", "热门题材榜", "题材龙头"):
        if dataset in DATASET_TABLES:
            op.execute(create_table_ddl(dataset))
    for table in DATASET_TABLES.values():
        if table in TABLES.values():
            continue
        op.execute(f'DROP TRIGGER IF EXISTS research_capture ON "{table}"')


def downgrade():
    """恢复旧触发器与来源配置，取消的任务不自动重放。"""
    op.execute("""
        UPDATE research_control SET options=research_control.options || collection_sources.options
        FROM collection_sources;
        DROP TABLE collection_sources;
        CREATE INDEX research_jobs ON job ((payload->'research'->>'key'),finished_at)
            WHERE payload ? 'research';
    """)
    for dataset, table in DATASET_TABLES.items():
        if dataset in TABLES or dataset in ("技术指标", "筹码分布", "热门题材榜", "题材龙头"):
            continue
        op.execute(f"""
            CREATE TRIGGER research_capture AFTER INSERT OR UPDATE OR DELETE ON "{table}"
            FOR EACH ROW EXECUTE FUNCTION research_capture('{dataset}');
        """)

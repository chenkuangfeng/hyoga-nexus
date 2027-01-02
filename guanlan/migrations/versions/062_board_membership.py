"""当前板块关系与退出历史。旧来源数据只读封存，不扩大逐股授权。"""

import json

import sqlalchemy as sa
from alembic import op

revision = "062"
down_revision = "061"
OLD = (
    "directory",
    "industry_members",
    "concept_members",
    "stock_industry",
    "stock_concepts",
)
NAMES = {"同花顺板块目录": "板块目录"}
for kind in ("行业", "概念"):
    NAMES.update(
        {
            f"同花顺个股{kind}": kind + "成员",
            f"同花顺{kind}日线": kind + "日线",
            f"同花顺{kind}资金首页": kind + "资金排行",
        }
    )


def _plans(db):
    """整板授权不能转换为逐股授权。保留原逐股范围，重新获取首次覆盖。"""
    db.execute(
        sa.text("""UPDATE collection_plan SET revision=revision+1
        WHERE code IN (SELECT plan_code FROM collection_dataset WHERE dataset LIKE '同花顺%');
        UPDATE job SET state='cancelled',finished_at=clock_timestamp(),error='scope_changed'
        WHERE state IN ('queued','running') AND payload->>'unit_dataset' LIKE '同花顺%';
        DELETE FROM collection_dataset WHERE dataset IN ('同花顺行业成员','同花顺概念成员');
        DELETE FROM collection_cursor WHERE dataset IN ('同花顺板块目录','同花顺行业成员','同花顺概念成员','同花顺个股行业','同花顺个股概念')""")
    )

    def rename(value):
        if isinstance(value, dict):
            return {rename(k): rename(v) for k, v in value.items()}
        if isinstance(value, list):
            return list(map(rename, value))
        if isinstance(value, str):
            return NAMES.get(
                value,
                value.removeprefix("同花顺")
                if value in ("同花顺行业成员", "同花顺概念成员")
                else value,
            )
        return value

    for code, ds, settings in db.execute(
        sa.text("SELECT code,dataset,settings FROM collection_dataset")
    ).all():
        for rule in settings.get("collection", {}).get("rules", {}).values():
            if "rotation" in rule.get("pools", []):
                rule["pools"].remove("rotation")
                if not rule["pools"]:
                    rule.update(scope="market", batch_limit=50)
        db.execute(
            sa.text(
                "UPDATE collection_dataset SET dataset=:ds, settings=CAST(:s AS jsonb) WHERE code=:c"
            ),
            dict(ds=rename(ds), s=json.dumps(rename(settings)), c=code),
        )
    for old, new in NAMES.items():
        db.execute(
            sa.text("UPDATE collection_cursor SET dataset=:new WHERE dataset=:old"),
            dict(old=old, new=new),
        )
    for code, minutes, revisions in db.execute(
        sa.text("SELECT code,refresh_minutes,revisions FROM collection_plan")
    ).all():
        db.execute(
            sa.text("""UPDATE collection_plan SET refresh_minutes=CAST(:m AS jsonb),
            revisions=CAST(:r AS jsonb) WHERE code=:c"""),
            dict(
                m=json.dumps(rename(minutes)), r=json.dumps(rename(revisions)), c=code
            ),
        )


def upgrade():
    """旧表单独封存，避免将板块分页推断为逐股完整观测。"""
    db = op.get_bind()
    _plans(db)
    for suffix in OLD:
        if db.scalar(sa.text(f"SELECT EXISTS(SELECT FROM public_ths_{suffix})")):
            op.execute(f"ALTER TABLE public_ths_{suffix} RENAME TO legacy_ths_{suffix}")
        else:
            op.execute(f"DROP TABLE public_ths_{suffix}")
    op.execute("""
    ALTER TABLE collection_cursor DROP COLUMN object_type;
    ALTER TABLE collection_cursor ADD COLUMN object_type text GENERATED ALWAYS AS (
        CASE WHEN symbol='' THEN 'market' WHEN dataset LIKE '指数%' THEN 'index'
             WHEN dataset LIKE '基金%' THEN 'fund'
             WHEN dataset IN ('板块目录','行业日线','概念日线','行业资金排行','概念资金排行') THEN 'board'
             WHEN symbol LIKE '__.%' THEN 'stock' ELSE 'subject' END) STORED;
    CREATE TABLE board_master(
        id bigserial PRIMARY KEY, board_type text NOT NULL, name text NOT NULL,
        taxonomy text NOT NULL, level int NOT NULL, parent_id bigint REFERENCES board_master,
        status text NOT NULL, updated_at timestamptz DEFAULT clock_timestamp() NOT NULL);
    CREATE INDEX board_label ON board_master(taxonomy,board_type,level,name);
    CREATE TABLE board_source_mapping(
        board_id bigint REFERENCES board_master, provider text NOT NULL, board_type text NOT NULL,
        source_code text,source_name text NOT NULL,quote_code text, job_id bigint REFERENCES job,
        business_date date NOT NULL, PRIMARY KEY(board_id,provider),
        UNIQUE(provider,board_type,source_code));
    CREATE TABLE board_membership(
        board_id bigint NOT NULL,symbol text NOT NULL,provider text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),job_id bigint NOT NULL REFERENCES job,
        row_id bigserial UNIQUE, PRIMARY KEY(board_id,symbol,provider),
        FOREIGN KEY(board_id,provider) REFERENCES board_source_mapping);
    CREATE INDEX membership_stock ON board_membership(symbol,board_id);
    CREATE TRIGGER input_change AFTER INSERT OR DELETE ON board_membership
        FOR EACH ROW EXECUTE FUNCTION mark_input_change();
    CREATE TABLE board_membership_history(
        id bigserial PRIMARY KEY,board_id bigint NOT NULL,symbol text NOT NULL,provider text NOT NULL,
        created_at timestamptz NOT NULL,job_id bigint NOT NULL REFERENCES job,
        deleted_at timestamptz NOT NULL DEFAULT clock_timestamp(),deleted_job_id bigint NOT NULL REFERENCES job,
        FOREIGN KEY(board_id,provider) REFERENCES board_source_mapping);
    CREATE INDEX membership_exit ON board_membership_history(symbol,deleted_at);
    CREATE VIEW board_intervals AS
        SELECT m.*,b.board_type,b.name subject,b.parent_id,s.source_code board_code,
            right(symbol,6) record_id,(created_at AT TIME ZONE 'Asia/Shanghai')::date business_date,
            (deleted_at AT TIME ZONE 'Asia/Shanghai')::date exit_date
        FROM (SELECT *,NULL::timestamptz deleted_at FROM board_membership UNION ALL
              SELECT board_id,symbol,provider,created_at,job_id,NULL::bigint,deleted_at FROM board_membership_history) m
        JOIN board_master b ON b.id=m.board_id JOIN board_source_mapping s USING(board_id,provider)
        WHERE (b.board_type='industry' AND b.level=2) OR b.board_type='concept';
    CREATE VIEW public_ths_directory AS
        SELECT b.id,'SH'::text market,''::text symbol,s.business_date,s.provider,b.id::text identity_key,
            s.job_id,b.updated_at,s.business_date trade_date,b.board_type subject,s.source_code record_id,
            s.source_code board_code,b.board_type,b.name,'{}'::jsonb extra
        FROM board_master b JOIN board_source_mapping s ON b.id=s.board_id WHERE b.status='listed';
    CREATE VIEW board_current AS
        SELECT i.row_id id,left(symbol,2) market,symbol,business_date,provider,
            concat_ws('/',board_id,symbol,provider) identity_key,job_id,created_at updated_at,
            symbol security_id,business_date trade_date,subject,record_id,board_code,
            p.name sector_l1,i.subject sector_l2,child.name sector_l3,i.subject concepts,
            i.board_type,'{}'::jsonb extra
        FROM board_intervals i LEFT JOIN board_master p ON p.id=i.parent_id
        LEFT JOIN LATERAL (SELECT b.name FROM board_membership m JOIN board_master b ON b.id=m.board_id
            WHERE b.parent_id=i.board_id AND m.symbol=i.symbol AND m.provider=i.provider LIMIT 1) child ON true
        WHERE deleted_at IS NULL;
    CREATE VIEW public_ths_stock_industry AS SELECT * FROM board_current WHERE board_type='industry';
    CREATE VIEW public_ths_stock_concepts AS SELECT * FROM board_current WHERE board_type='concept';
    DROP TRIGGER input_archive ON security_master;
    CREATE TABLE legacy_security_duplicates AS SELECT * FROM security_master WHERE id NOT IN
        (SELECT DISTINCT ON(market,symbol) id FROM security_master ORDER BY market,symbol,business_date DESC,updated_at DESC,id DESC);
    DELETE FROM security_master WHERE id IN (SELECT id FROM legacy_security_duplicates);
    DO $$ BEGIN IF NOT EXISTS(SELECT FROM legacy_security_duplicates) THEN
        DROP TABLE legacy_security_duplicates;
    END IF; END $$;
    UPDATE security_master SET identity_key=symbol WHERE identity_key<>symbol;
    """)


def downgrade():
    """仅空关系库可回退，避免丢失新增记录。"""
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS(SELECT FROM board_master) OR EXISTS(SELECT FROM collection_dataset)"
        )
    ):
        raise RuntimeError("请恢复升级前备份")
    op.execute("""DROP VIEW public_ths_stock_industry,public_ths_stock_concepts,public_ths_directory;
        DROP VIEW board_current; DROP VIEW board_intervals;
        DROP TABLE board_membership_history,board_membership,board_source_mapping,board_master;
        DO $$ BEGIN IF to_regclass('legacy_security_duplicates') IS NOT NULL THEN
            INSERT INTO security_master SELECT * FROM legacy_security_duplicates;
            DROP TABLE legacy_security_duplicates;
        END IF; END $$;
        CREATE TRIGGER input_archive AFTER INSERT OR UPDATE OR DELETE ON security_master
            FOR EACH ROW EXECUTE FUNCTION archive_input()""")
    for suffix in OLD:
        op.execute(
            f"ALTER TABLE IF EXISTS legacy_ths_{suffix} RENAME TO public_ths_{suffix}"
        )
    # 恢复 057 依赖的空表和审计触发器，非空封存表保留原触发器。
    op.get_context().script.get_revision("048").module.upgrade()
    for kind in ("industry", "concept"):
        table = f"public_ths_{kind}_members"
        for trigger, fn in (
            ("input_change", "mark_input_change"),
            ("input_archive", "archive_input"),
        ):
            op.execute(f"""CREATE OR REPLACE TRIGGER {trigger} AFTER INSERT OR UPDATE OR DELETE
                ON {table} FOR EACH ROW EXECUTE FUNCTION {fn}()""")

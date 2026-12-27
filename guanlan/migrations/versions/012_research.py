"""独立研究需求、事件、来源策略与不可变观测记录。"""

from alembic import op
from guanlan.collection.public_catalog import TABLES
from guanlan.collection.tables import DATASET_TABLES

revision = "012"
down_revision = "011"


def upgrade():
    op.execute("""
    CREATE TABLE research_control (
      singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
      version bigint NOT NULL DEFAULT 1, options jsonb NOT NULL DEFAULT '{}',
      next_check timestamptz, blocked text
    );
    INSERT INTO research_control DEFAULT VALUES;
    CREATE TABLE research_policy (
      version bigint PRIMARY KEY, options jsonb NOT NULL, changed_at timestamptz DEFAULT clock_timestamp()
    );
    CREATE INDEX research_jobs ON job ((payload->'research'->>'key'),finished_at) WHERE payload ? 'research';
    CREATE TABLE research_probe (provider text PRIMARY KEY, checked_at timestamptz NOT NULL, result jsonb NOT NULL);
    CREATE TABLE research_demand (
      id bigserial PRIMARY KEY, spec jsonb NOT NULL,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      expires_at timestamptz, revoked_at timestamptz
    );
    CREATE TABLE research_hit (
      rule text NOT NULL, symbol text NOT NULL, day date NOT NULL,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      settings jsonb NOT NULL, admitted boolean NOT NULL DEFAULT false,
      PRIMARY KEY(rule,symbol,day)
    );
    CREATE TABLE research_revision (
      id bigserial PRIMARY KEY, dataset text NOT NULL, market text NOT NULL,
      symbol text NOT NULL, identity_key text NOT NULL, day date NOT NULL,
      observed timestamptz NOT NULL DEFAULT clock_timestamp(),
      removed boolean NOT NULL, body jsonb NOT NULL
    );
    CREATE INDEX research_history ON research_revision(dataset,symbol,day,identity_key,id DESC);
    CREATE TABLE research_snapshot (
      id bigserial PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      query jsonb NOT NULL, evidence bigint[] NOT NULL, notes jsonb NOT NULL
    );
    CREATE TABLE research_cache (
      job_id bigint PRIMARY KEY REFERENCES job(id), target text NOT NULL,
      lo date NOT NULL, hi date NOT NULL, expires_at timestamptz NOT NULL
    );
    CREATE INDEX research_cache_target ON research_cache(target,expires_at);
    CREATE TABLE research_reference (
      snapshot_id bigint REFERENCES research_snapshot(id),job_id bigint REFERENCES research_cache(job_id),
      PRIMARY KEY(snapshot_id,job_id)
    );
    CREATE INDEX research_reference_job ON research_reference(job_id);
    CREATE FUNCTION research_capture() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE
      doc jsonb;
      sid text;
    BEGIN
      IF TG_OP='DELETE' THEN doc:=to_jsonb(OLD); ELSE doc:=to_jsonb(NEW); END IF;
      sid:=doc->>'symbol';
      INSERT INTO research_revision(dataset,market,symbol,identity_key,day,removed,body)
      VALUES(TG_ARGV[0],COALESCE(doc->>'market',split_part(sid,'.',1)),sid,
             COALESCE(doc->>'identity_key',sid||':'|| (doc->>'day')),
             COALESCE(doc->>'business_date',doc->>'day')::date,TG_OP='DELETE',doc);
      RETURN NULL;
    END $$;
    """)
    for dataset, table in DATASET_TABLES.items():
        # 既有 011 库尚无 013 引入的指标表，不能提前安装触发器。
        if dataset in TABLES or dataset in ("技术指标", "筹码分布", "热门题材榜", "题材龙头"):
            continue
        # 升级时的当前值只证明升级时可见，不能倒签成原交易日已入库。
        op.execute(f"""
        CREATE TRIGGER research_capture AFTER INSERT OR UPDATE OR DELETE ON "{table}"
        FOR EACH ROW EXECUTE FUNCTION research_capture('{dataset}');
        INSERT INTO research_revision(dataset,market,symbol,identity_key,day,removed,body)
        SELECT '{dataset}',COALESCE(doc->>'market',split_part(symbol,'.',1)),symbol,
               COALESCE(doc->>'identity_key',symbol||':'||(doc->>'day')),
               COALESCE(doc->>'business_date',doc->>'day')::date,false,doc
        FROM (SELECT symbol,to_jsonb(t) doc FROM "{table}" t) src;
        """)


def downgrade():
    op.execute("""
    DROP FUNCTION research_capture() CASCADE;
    DROP INDEX research_jobs;
    DROP TABLE research_reference,research_cache,research_policy,research_probe,research_snapshot,research_revision,research_hit,research_demand,research_control;
    """)

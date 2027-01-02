"""输入变更、历史版本、质量批次与模型数值快照。"""

from alembic import op

revision = "057"
down_revision = "056"

HISTORY = [
    "financial_indicator",
    "security_master",
    "trade_calendar",
    "index_daily_bar",
    "public_index_stock_cons_weight_csindex",
    "public_ths_concept_members",
    "public_ths_industry_members",
    "lhb_event",
    "lhb_seat",
]
FACTS = HISTORY + ["capital_flow", "adjust_factor", "share_capital", "parquet_file"]


def upgrade():
    """变动和版本与写入同事务。每个事务、表、证券只需一个失效标记。"""
    op.execute("""
    CREATE TABLE input_delta(
        tx bigint DEFAULT txid_current(), relation text, symbol text,
        PRIMARY KEY(tx,relation,symbol));
    CREATE TABLE input_version(
        id bigserial PRIMARY KEY, relation text NOT NULL, market text NOT NULL,
        symbol text NOT NULL, identity_key text NOT NULL, business_date date NOT NULL,
        observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        operation text NOT NULL, body jsonb NOT NULL);
    CREATE INDEX input_versions ON input_version(relation,symbol,business_date,id);
    CREATE INDEX input_key ON input_version(relation,market,identity_key,id);
    CREATE FUNCTION mark_input_change() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE t text := TG_TABLE_NAME; s text;
    BEGIN
      IF TG_TABLE_NAME='parquet_file' THEN
        t := coalesce(NEW.dataset,OLD.dataset);
      END IF;
      s := coalesce(NEW.symbol,OLD.symbol,'');
      IF t IN ('security_master','trade_calendar') THEN s := ''; END IF;
      INSERT INTO input_delta(relation,symbol) VALUES(t,s) ON CONFLICT DO NOTHING;
      IF TG_OP='UPDATE' AND NEW.symbol IS DISTINCT FROM OLD.symbol THEN
        INSERT INTO input_delta(relation,symbol) VALUES(t,coalesce(OLD.symbol,'')) ON CONFLICT DO NOTHING;
      END IF;
      RETURN NULL;
    END $$;
    CREATE FUNCTION archive_input() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE r jsonb;
    BEGIN
      r := CASE WHEN TG_OP='DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
      INSERT INTO input_version(relation,market,symbol,identity_key,business_date,operation,body)
      VALUES(TG_TABLE_NAME,r->>'market',coalesce(r->>'symbol',''),r->>'identity_key',
        (r->>'business_date')::date,TG_OP,r);
      RETURN NULL;
    END $$;
    CREATE TABLE input_receipt(
        id bigserial PRIMARY KEY, job_id bigint NOT NULL, dataset text NOT NULL,
        market text NOT NULL, provider text NOT NULL, first_day date NOT NULL,
        last_day date NOT NULL, records int NOT NULL, fields text[] NOT NULL,
        digest text NOT NULL, observed_at timestamptz DEFAULT clock_timestamp(),
        UNIQUE(job_id,dataset,market,provider,digest));
    CREATE INDEX input_receipt_lookup ON input_receipt(dataset, market,provider,id DESC);
    CREATE TABLE quality_run(
        id bigserial PRIMARY KEY, mode text NOT NULL, rule_version text NOT NULL,
        state text NOT NULL DEFAULT 'running', started_at timestamptz DEFAULT clock_timestamp(),
        heartbeat timestamptz DEFAULT clock_timestamp(), finished_at timestamptz,
        scope text, total int DEFAULT 0, processed int DEFAULT 0,
        cancelled boolean DEFAULT false, report jsonb, error text);
    CREATE TABLE quality_progress(run_id bigint PRIMARY KEY REFERENCES quality_run ON DELETE CASCADE,
        heartbeat timestamptz DEFAULT clock_timestamp(),processed int DEFAULT 0,total int DEFAULT 0);
    CREATE TABLE quality_issue(
        run_id bigint REFERENCES quality_run ON DELETE CASCADE, symbol text,
        field text, first_day date, last_day date, count int, state text,
        PRIMARY KEY(run_id,symbol,field,state,first_day));
    CREATE TABLE quant_input_block(
        model_id bigint REFERENCES quant_model ON DELETE CASCADE, ordinal int,
        payload bytea NOT NULL, PRIMARY KEY(model_id,ordinal));
    """)
    for table in FACTS:
        op.execute(f"""CREATE TRIGGER input_change AFTER INSERT OR UPDATE OR DELETE ON "{table}"
            FOR EACH ROW EXECUTE FUNCTION mark_input_change()""")
    for table in HISTORY:
        op.execute(f"""CREATE TRIGGER input_archive AFTER INSERT OR UPDATE OR DELETE ON "{table}"
            FOR EACH ROW EXECUTE FUNCTION archive_input()""")


def downgrade():
    """删除独立审计、批次和快照，不改动当前业务事实。"""
    for table in HISTORY:
        op.execute(f'DROP TRIGGER input_archive ON "{table}"')
    for table in FACTS:
        op.execute(f'DROP TRIGGER input_change ON "{table}"')
    op.execute("""DROP FUNCTION archive_input(),mark_input_change();
    DROP TABLE quant_input_block,quality_progress,quality_issue,quality_run,input_receipt,input_version,input_delta""")

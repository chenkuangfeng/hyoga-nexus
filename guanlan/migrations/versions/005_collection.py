"""六个默认停用的分组任务与不可变数据修订。"""

from alembic import op

revision = "005"
down_revision = "004"


def upgrade():
    op.execute("""
    ALTER TABLE schedule_task DROP CONSTRAINT schedule_task_kind_check;
    ALTER TABLE schedule_task ADD CONSTRAINT schedule_task_kind_check
      CHECK(kind IN ('preview','daily','collection'));
    INSERT INTO schedule_task(code,name,description,kind,network,schedule_type,schedule_config)
      SELECT code,label,'按数据集和市场独立配置，默认关闭。','collection',true,
        'daily',jsonb_build_object('time','18:30','weekdays_only',false)
      FROM (VALUES ('reference','基础与市场'),('prices','行情与交易'),
        ('flows','资金与榜单'),('reports','财务与估值'),
        ('events','股东与事件'),('macro','宏观与汇率')) AS groups(code,label);
    CREATE UNIQUE INDEX collection_active ON job(schedule_code)
      WHERE kind='collection' AND state IN ('queued','running');
    CREATE TABLE collection_pace (vendor text PRIMARY KEY, next_at timestamptz NOT NULL);
    CREATE TABLE collected (
      id bigserial PRIMARY KEY, dataset text NOT NULL, market text NOT NULL,
      symbol text NOT NULL, business_date date NOT NULL, provider text NOT NULL,
      identity_key text NOT NULL, revision integer NOT NULL,
      job_id bigint NOT NULL REFERENCES job(id), body jsonb NOT NULL,
      fetched_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE(dataset,market,provider,identity_key,revision)
    );
    CREATE INDEX collected_query ON collected(dataset,market,business_date DESC,symbol);
    """)


def downgrade():
    op.execute("""
    DROP TABLE collected;
    DROP TABLE collection_pace;
    DROP INDEX collection_active;
    UPDATE job SET schedule_code=NULL WHERE kind='collection';
    DELETE FROM schedule_task WHERE kind='collection';
    ALTER TABLE schedule_task DROP CONSTRAINT schedule_task_kind_check;
    ALTER TABLE schedule_task ADD CONSTRAINT schedule_task_kind_check CHECK(kind IN ('preview','daily'));
    """)

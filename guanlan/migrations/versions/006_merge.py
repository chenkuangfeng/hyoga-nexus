"""合并旧计划，保留原始配置和作业归属供回退。"""

from alembic import op

revision = "006"
down_revision = "005"


def upgrade():
    op.execute("""
    CREATE TABLE retired_schedule AS SELECT * FROM schedule_task WHERE kind <> 'collection';
    UPDATE job SET state='cancelled',finished_at=now(),lease_until=NULL,generation=generation+1
      WHERE kind IN ('preview','daily') AND state IN ('queued','running');
    UPDATE job SET schedule_code='prices' WHERE schedule_code IN ('daily_sync','plan_preview');
    DELETE FROM schedule_task WHERE kind <> 'collection';
    UPDATE owner_account SET daily_sync=false;
    WITH legacy AS (
      SELECT schedule_type,schedule_config AS cfg,
        COALESCE(schedule_config->'scope',(
          SELECT jsonb_build_object('symbols',jsonb_agg(DISTINCT s),
            'years',min(CASE WHEN mode='deep' THEN 10 ELSE 3 END))
          FROM pool CROSS JOIN LATERAL jsonb_array_elements_text(symbols) AS x(s)
          HAVING count(*)>0
        )) AS scope FROM retired_schedule WHERE code='daily_sync'
    )
    UPDATE schedule_task SET schedule_type=legacy.schedule_type,
      schedule_config=(cfg-'scope') || jsonb_build_object(
        'requests_per_minute',coalesce((cfg->>'requests_per_minute')::integer,60),
        'collection',scope || jsonb_build_object('source','tencent','datasets',jsonb_build_array('日线'),
          'markets',(SELECT jsonb_agg(DISTINCT split_part(s,'.',1))
            FROM jsonb_array_elements_text(scope->'symbols') AS x(s))))
    FROM legacy WHERE code='prices' AND NOT enabled AND NOT schedule_config ? 'collection'
      AND jsonb_array_length(scope->'symbols') BETWEEN 1 AND 10000;
    """)


def downgrade():
    op.execute("""
    INSERT INTO schedule_task SELECT * FROM retired_schedule;
    UPDATE job SET schedule_code=CASE kind WHEN 'daily' THEN 'daily_sync' ELSE 'plan_preview' END
      WHERE schedule_code='prices' AND kind IN ('daily','preview');
    UPDATE owner_account SET daily_sync=(SELECT enabled FROM retired_schedule WHERE code='daily_sync');
    DROP TABLE retired_schedule;
    """)

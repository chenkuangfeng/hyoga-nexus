"""统一计划任务调度定义与执行日志关联。"""

from alembic import op

revision = "003"
down_revision = "002"


def upgrade():
    op.execute("""
    CREATE TABLE schedule_task (
      code text PRIMARY KEY,
      name text NOT NULL,
      description text NOT NULL DEFAULT '',
      kind text NOT NULL CHECK(kind IN ('preview','daily')),
      network boolean NOT NULL DEFAULT false,
      enabled boolean NOT NULL DEFAULT false,
      schedule_type text NOT NULL CHECK(schedule_type IN ('daily','interval','cron')),
      schedule_config jsonb NOT NULL,
      timezone text NOT NULL DEFAULT 'Asia/Shanghai',
      next_run_at timestamptz,
      last_run_at timestamptz,
      updated_at timestamptz NOT NULL DEFAULT now()
    );

    INSERT INTO schedule_task(
      code, name, description, kind, network, enabled,
      schedule_type, schedule_config, timezone, next_run_at
    ) VALUES (
      'plan_preview',
      '清单采集计划预览',
      '离线合并当前轻养与精养清单的证券窗口，生成采集计划预览，不触发外部联网请求。',
      'preview',
      false,
      true,
      'daily',
      '{"time":"00:00","weekdays_only":false}'::jsonb,
      'Asia/Shanghai',
      ((now() AT TIME ZONE 'Asia/Shanghai')::date::timestamp AT TIME ZONE 'Asia/Shanghai')
    ) ON CONFLICT (code) DO NOTHING;

    INSERT INTO schedule_task(
      code, name, description, kind, network, enabled,
      schedule_type, schedule_config, timezone, next_run_at
    ) VALUES (
      'daily_sync',
      '清单日线同步',
      '联网拉取已授权清单内沪深京港股票的不复权日线，默认关闭自动调度，需用户显式开启。',
      'daily',
      true,
      COALESCE((SELECT daily_sync FROM owner_account LIMIT 1), false),
      'daily',
      '{"time":"18:00","weekdays_only":false}'::jsonb,
      'Asia/Shanghai',
      CASE
        WHEN COALESCE((SELECT daily_sync FROM owner_account LIMIT 1), false) THEN
          (((now() AT TIME ZONE 'Asia/Shanghai')::date + time '18:00') AT TIME ZONE 'Asia/Shanghai')
        ELSE NULL
      END
    ) ON CONFLICT (code) DO NOTHING;

    ALTER TABLE job ADD COLUMN schedule_code text REFERENCES schedule_task(code);
    ALTER TABLE job ADD COLUMN trigger_type text NOT NULL DEFAULT 'manual'
      CHECK(trigger_type IN ('manual','scheduled'));
    ALTER TABLE job ADD COLUMN finished_at timestamptz;

    UPDATE job SET
      schedule_code = CASE WHEN kind = 'daily' THEN 'daily_sync' ELSE 'plan_preview' END,
      trigger_type = CASE
        WHEN request_key LIKE 'daily:%' OR request_key LIKE 'sync:auto:%' THEN 'scheduled'
        ELSE 'manual'
      END
    WHERE schedule_code IS NULL;

    CREATE INDEX job_schedule_idx ON job(schedule_code, id DESC);
    """)


def downgrade():
    op.execute("""
    DROP INDEX IF EXISTS job_schedule_idx;
    ALTER TABLE job DROP COLUMN IF EXISTS finished_at;
    ALTER TABLE job DROP COLUMN IF EXISTS trigger_type;
    ALTER TABLE job DROP COLUMN IF EXISTS schedule_code;
    DROP TABLE IF EXISTS schedule_task;
    """)

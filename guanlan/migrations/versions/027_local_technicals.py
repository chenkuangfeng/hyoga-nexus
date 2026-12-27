"""由本地评分服务维护技术指标，升级不新增网络采集范围。"""

from alembic import op

revision = "027"
down_revision = "026"


def upgrade():
    """旧计划移除技术指标，纯指标计划停用。旧版本进度只需首次回放一次。"""
    op.execute("""
        UPDATE schedule_task SET
          enabled=enabled AND jsonb_array_length(schedule_config#>'{collection,datasets}')>1,
          schedule_config=CASE WHEN jsonb_array_length(schedule_config#>'{collection,datasets}')=1
            THEN schedule_config-'collection'
            ELSE jsonb_set(schedule_config,'{collection,datasets}',
              (schedule_config#>'{collection,datasets}')-'技术指标') END
        WHERE code='prices' AND (schedule_config#>'{collection,datasets}') ? '技术指标';
        UPDATE score_progress SET checked_at='1970-01-01 00:00:00+00';
    """)


def downgrade():
    """保留现有计划及评分，不擅自恢复已移除的采集项。"""

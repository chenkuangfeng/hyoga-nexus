"""新增默认关闭的 A 股快照计划，复用现有行情和任务表。"""

from alembic import op

revision = "026"
down_revision = "025"


def upgrade():
    """首次由用户选择交易所，定时触发再核对交易日和时段。"""
    # 既有共享证券均由全市场日线登记。显式标记，防止仅启用快照扩大日线共享范围。
    op.execute(
        "INSERT INTO shared_dataset SELECT symbol,'日线' FROM shared_security ON CONFLICT DO NOTHING"
    )
    op.execute("""INSERT INTO schedule_task(code,name,description,kind,network,enabled,schedule_type,schedule_config)
        VALUES ('quotes','全市场快照','按沪深京名录批量更新最新行情，定时仅在已确认的交易时段执行。',
        'collection',true,false,'cron',
        jsonb_build_object('expression','*/5 9-11,13-15 * * 1-5','requests_per_minute',60))""")


def downgrade():
    """保留已发布的共享快照及其作业引用。"""
    op.execute(
        "UPDATE job SET schedule_code=NULL WHERE schedule_code='quotes'; DELETE FROM schedule_task WHERE code='quotes'"
    )

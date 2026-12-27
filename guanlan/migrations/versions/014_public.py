"""扩充公开来源和四项独立计划，原任务及授权不变。"""

from alembic import op
from guanlan.collection.public_catalog import TABLES
from guanlan.collection.tables import create_table_ddl

revision = "014"
down_revision = "013"


def upgrade():
    """空库的 010 也会创建业务表，升级旧库时补齐。"""
    for name in TABLES:
        op.execute(create_table_ddl(name))
    op.execute("""
    INSERT INTO schedule_task(code,name,description,kind,network,enabled,schedule_type,schedule_config)
    SELECT code,label,detail,'collection',true,false,'daily',
      jsonb_build_object('time','19:30','weekdays_only',true,'requests_per_minute',30)
    FROM (VALUES
      ('boards','板块与指数','板块行情、成员、资金、估值和中证调样公告。'),
      ('media','新闻与互动','自选股新闻、交易所互动问答、投票与机构参与度。'),
      ('funds','基金与机构','沪深 ETF 份额、基金持仓、行业配置与互联互通机构统计。'),
      ('cross','跨市场与衍生品','AH 股比价、转债正股比价及价值序列。')
    ) AS t(code,label,detail)
    """)


def downgrade():
    """保留已采集事实，历史任务解除计划关联。"""
    op.execute("""
    UPDATE job SET schedule_code=NULL WHERE schedule_code IN ('boards','media','funds','cross');
    DELETE FROM schedule_task WHERE code IN ('boards','media','funds','cross');
    """)

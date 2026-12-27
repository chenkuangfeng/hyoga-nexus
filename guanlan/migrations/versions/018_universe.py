"""共享行情计划和可供选股的 A 股名录。"""

from alembic import op

revision = "018"
down_revision = "017"


def upgrade():
    op.execute("""
    INSERT INTO schedule_task(code,name,description,kind,network,enabled,schedule_type,schedule_config)
    VALUES ('universe','全市场行情','沪深京共享日线与复权因子，历史初始化需手动触发。','collection',true,false,'daily',
      jsonb_build_object('time','18:30','weekdays_only',true,'requests_per_minute',30));
    CREATE TABLE shared_security(symbol text PRIMARY KEY);
    CREATE VIEW a_share AS
      SELECT symbol,split_part(symbol,'.',1) AS market,name,list_date FROM (
        SELECT DISTINCT ON (symbol) symbol,name,list_date,delist_date
        FROM security_master
        WHERE symbol ~ '^(SH[.]6|SZ[.][03]|BJ[.][489])[0-9]{5}$'
          AND business_date <= (now() AT TIME ZONE 'Asia/Shanghai')::date
        ORDER BY symbol,business_date DESC,updated_at DESC,id DESC
      ) s WHERE (delist_date IS NULL OR delist_date > (now() AT TIME ZONE 'Asia/Shanghai')::date)
        AND (list_date IS NULL OR list_date <= (now() AT TIME ZONE 'Asia/Shanghai')::date);
    """)


def downgrade():
    op.execute("""
    DROP VIEW a_share;
    DROP TABLE shared_security;
    UPDATE job SET schedule_code=NULL WHERE schedule_code='universe';
    DELETE FROM schedule_task WHERE code='universe';
    """)

"""席位来源字段和自动标注溯源。"""

from alembic import op

revision = "060"
down_revision = "059"


def upgrade() -> None:
    """早期建表迁移按现行字段字典生成，已有列跳过，旧行不虚构数据。"""
    op.execute("""
        ALTER TABLE lhb_seat
          ADD COLUMN IF NOT EXISTS dept_code_old text,
          ADD COLUMN IF NOT EXISTS trade_id text,
          ADD COLUMN IF NOT EXISTS reason_code text,
          ADD COLUMN IF NOT EXISTS accum_volume numeric,
          ADD COLUMN IF NOT EXISTS rise_probability_3day numeric,
          ADD COLUMN IF NOT EXISTS total_buyer_salestimes_3day bigint;
        ALTER TABLE dragon_seat_profile
          ADD COLUMN automatic boolean NOT NULL DEFAULT false,
          ADD COLUMN directory_day date,
          DROP CONSTRAINT dragon_seat_profile_seat_type_check,
          ADD CONSTRAINT seat_type_allowed CHECK
            (seat_type IN ('机构','游资','外资','陆股通','量化','券商自营'));
    """)


def downgrade() -> None:
    """旧结构无法容纳识别来源和扩展字段，有数据时禁止无损降级以外的操作。"""
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM dragon_seat_profile
                     WHERE automatic OR seat_type NOT IN ('机构','游资'))
             OR EXISTS (SELECT 1 FROM lhb_seat WHERE
               num_nonnulls(dept_code_old,trade_id,reason_code,accum_volume,
                            rise_probability_3day,total_buyer_salestimes_3day)>0) THEN
            RAISE EXCEPTION '已存在扩展席位数据，无法无损降级';
          END IF;
        END $$;
        ALTER TABLE lhb_seat DROP COLUMN dept_code_old, DROP COLUMN trade_id,
          DROP COLUMN reason_code, DROP COLUMN accum_volume,
          DROP COLUMN rise_probability_3day, DROP COLUMN total_buyer_salestimes_3day;
        ALTER TABLE dragon_seat_profile
          DROP CONSTRAINT seat_type_allowed,
          ADD CONSTRAINT dragon_seat_profile_seat_type_check CHECK (seat_type IN ('机构','游资')),
          DROP COLUMN automatic, DROP COLUMN directory_day;
    """)

"""席位资料按代码和生效日独立保存，交易披露不参与迁移。"""

from alembic import op

revision = "059"
down_revision = "058"


def upgrade() -> None:
    """原位保留所有标注版本，仅拆分前端约定的机构和游资前缀。"""
    op.execute("""
        ALTER TABLE dragon_alias RENAME TO dragon_seat_profile;
        ALTER TABLE dragon_seat_profile RENAME CONSTRAINT dragon_alias_pkey TO dragon_seat_profile_pkey;
        ALTER TABLE dragon_seat_profile RENAME COLUMN label TO seat_name;
        ALTER TABLE dragon_seat_profile
            ADD COLUMN seat_type text CHECK (seat_type IN ('机构','游资')),
            ADD COLUMN score numeric,
            ADD COLUMN trading_style text;
        UPDATE dragon_seat_profile
        SET seat_type=left(seat_name,2), seat_name=substr(seat_name,4)
        WHERE seat_name ~ '^(机构|游资)[：:][[:space:]]*[^[:space:]]';
    """)


def downgrade() -> None:
    """恢复旧标注格式。有后续研究数据时阻止静默丢失。"""
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM dragon_seat_profile
                       WHERE score IS NOT NULL OR trading_style IS NOT NULL) THEN
                RAISE EXCEPTION '席位资料已有评分或交易风格，无法无损降级';
            END IF;
        END $$;
        UPDATE dragon_seat_profile SET seat_name=seat_type || '：' || seat_name
        WHERE seat_type IS NOT NULL;
        ALTER TABLE dragon_seat_profile DROP COLUMN seat_type, DROP COLUMN score,
            DROP COLUMN trading_style;
        ALTER TABLE dragon_seat_profile RENAME COLUMN seat_name TO label;
        ALTER TABLE dragon_seat_profile RENAME CONSTRAINT dragon_seat_profile_pkey TO dragon_alias_pkey;
        ALTER TABLE dragon_seat_profile RENAME TO dragon_alias;
    """)

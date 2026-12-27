"""行情快照按证券保留最新报价。回退只能恢复结构，历史报价需从备份恢复。"""

from alembic import op

revision = "022"
down_revision = "021"

FIELDS = ("name", "change", "change_pct", "turnover", "pe_ttm", "pb", "amplitude")


def upgrade():
    """先锁表去重，再将扩展指标转为独立列。非法非空数字会使整个迁移回滚。"""
    op.execute("LOCK TABLE quote_snapshot IN ACCESS EXCLUSIVE MODE")
    # 010 对新安装使用当前字段字典，已有部署才需要补列。
    for field in FIELDS:
        kind = "text" if field == "name" else "numeric"
        op.execute(
            f'ALTER TABLE quote_snapshot ADD COLUMN IF NOT EXISTS "{field}" {kind}'
        )
    op.execute("""
        DELETE FROM quote_snapshot WHERE id IN (
            SELECT id FROM (
                SELECT id, row_number() OVER (
                    PARTITION BY market, symbol
                    ORDER BY quote_at DESC NULLS LAST, updated_at DESC, id DESC
                ) AS pos FROM quote_snapshot
            ) ranked WHERE pos > 1
        )
    """)
    # json_build_array 与 normalize 的 JSON 序列化一致，证券代码只含 ASCII。
    assignments = [
        "identity_key = encode(sha256(convert_to(json_build_array(symbol)::text, 'UTF8')), 'hex')",
        "name = coalesce(name, extra->>'name')",
    ]
    for key in (*FIELDS[1:], "volume", "amount"):
        col = "cum_" + key if key in ("volume", "amount") else key
        assignments.append(
            f""""{col}" = coalesce("{col}", CASE WHEN trim(extra->>'{key}') NOT IN ('', '-', '--')
                THEN (extra->>'{key}')::numeric END)"""
        )
    keys = ", ".join(f"'{key}'" for key in (*FIELDS, "volume", "amount", "raw_volume"))
    assignments.append(f"extra = extra - ARRAY[{keys}]")
    op.execute("UPDATE quote_snapshot SET " + ", ".join(assignments))
    op.execute("""ALTER TABLE quote_snapshot
        ALTER COLUMN quote_at SET NOT NULL,
        ADD CONSTRAINT quote_snapshot_security UNIQUE (market, symbol)""")


def downgrade():
    """将保留的报价恢复为按日业务键及旧版扩展字段。"""
    op.execute("""ALTER TABLE quote_snapshot DROP CONSTRAINT quote_snapshot_security,
        ALTER COLUMN quote_at DROP NOT NULL""")
    pairs = ", ".join(f"""'{key}', "{key}" """ for key in FIELDS)
    op.execute(f"""UPDATE quote_snapshot SET
        identity_key = encode(sha256(convert_to(
            json_build_array(symbol, to_char(business_date, 'YYYY-MM-DD'))::text, 'UTF8')), 'hex'),
        extra = extra || jsonb_strip_nulls(jsonb_build_object({pairs}))""")
    for field in FIELDS:
        op.execute(f'ALTER TABLE quote_snapshot DROP COLUMN "{field}"')

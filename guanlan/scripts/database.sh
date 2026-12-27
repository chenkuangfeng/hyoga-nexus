#!/bin/sh
# 在配置好 PGHOST/PGUSER/PGDATABASE 的环境运行，只允许恢复至空库。
set -eu
umask 077
: "${PGDATABASE:?specify PGDATABASE}"
case "${1:-}" in
  backup)
    # 会话与服务令牌不随备份恢复。
    set -C
    pg_dump -Fc --no-owner --exclude-table-data=access_key >"${2:?specify new dump path}"
    python3 "$(dirname "$0")/parquet_backup.py" backup "$2"
    ;;
  restore)
    test "$(psql -XAt -v ON_ERROR_STOP=1 -c "SELECT count(*) FROM pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema')")" = 0 || { echo '目标库非空' >&2; exit 1; }
    python3 "$(dirname "$0")/parquet_backup.py" restore "${2:?specify dump path}"
    pg_restore --single-transaction --no-owner --no-privileges -d "$PGDATABASE" "${2:?specify dump path}"
    ;;
  *) echo 'database.sh backup|restore FILE' >&2; exit 2;;
esac

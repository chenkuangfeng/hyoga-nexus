# 平台关系数据迁移

平台关系数据同时部署在 SQLite（本地单机）和 PostgreSQL（多租户部署）上。同一份迁移链必须能在两种数据库上从空库执行到 `head`，配置入口是 `configs/nexus.toml` 的 `[database].url`。

## 编写迁移的兼容规则

- 布尔默认值使用 `sa.true()` / `sa.false()`：SQLite 渲染为 `1` / `0`，PostgreSQL 渲染为 `true` / `false`。不要对 `sa.Boolean()` 使用 `sa.text('0')`、`sa.text('1')` 或整数默认值，PostgreSQL 会拒绝 `BOOLEAN DEFAULT 0`。
- 字符串、整数和 JSON 默认值照常使用 Python 值或 `sa.text(...)`；模型侧布尔默认值同样使用 `true()` / `false()`，避免与迁移生成的 DDL 不一致。
- SQLite 的 `ALTER TABLE` 能力有限：增删列、修改约束和可空性使用 `op.batch_alter_table`；PostgreSQL 下 batch 操作会退化为普通 `ALTER`。
- 仅 SQLite 支持的对象（例如 FTS5 虚拟表）先判断 `bind.dialect.name == 'sqlite'`，必要时再检查 `keyword_index_supported(bind)`。
- 部分索引用 `sqlite_where` / `postgresql_where` 分别给出条件；SQLite 的布尔列存为 `0` / `1`，索引条件写 `is_primary = 1`，PostgreSQL 写 `is_primary`。

## 验证

- SQLite：`uv run --locked pytest tests/test_platform_migrations.py`，从空库升级到 `head` 并比对模型元数据。
- PostgreSQL：把 `NEXUS_TEST_POSTGRES_URL` 指向库名含 `test` 的专用数据库，然后运行 `uv run --locked pytest tests/test_platform_postgres.py`。用例会创建独立的 schema、执行完整迁移并在结束时删除。

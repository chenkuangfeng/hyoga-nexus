# 设计

## 问题

SQLite 文件库只有一个写者。旧实现通过 engine 级 `begin` 事件在每次事务开始时执行 `BEGIN IMMEDIATE`，因此只要
Session 执行了 SELECT，也会先取得写锁。API 轮询 wiki stats、图谱状态、成员和会话等只读页面时，会与 worker 的
任务领取、心跳、租约续期和构建写入争用同一把锁；写者等待超过 `busy_timeout` 后返回 `database is locked`。

## 事务策略

`configure_sqlite_concurrency` 改为在语句执行前决定是否开启写事务：

1. 连接未处于事务中时，用 SQLAlchemy 语句类型和文本首关键字分类。
2. SELECT 及只读 CTE 保持 autocommit，不执行 `BEGIN`，WAL 下可直接读取已提交快照。
3. INSERT、UPDATE、DELETE、DDL、写 CTE 等首次写语句执行 `BEGIN IMMEDIATE`，继续使用 `busy_timeout` 排队。
4. 显式 `Session.begin()` 通过 Session `after_begin` 钩子立即执行 `BEGIN IMMEDIATE`；该钩子只作用于配置了
   SQLite 并发策略的 engine。
5. `PRAGMA`、`BEGIN`、`COMMIT`、`ROLLBACK` 等事务控制语句不重复开启事务。

连接仍设置 `isolation_level = None`，避免 sqlite3 驱动隐式开启事务而绕过上述控制；WAL、30 秒忙等待和
`check_same_thread=False` 保持不变。

## 只读事务边界

SQLAlchemy Session 即使没有打开真实数据库事务，也会维护一个逻辑事务。需要“先读后写”的接口如果直接调用
`Session.begin()` 会遇到已有事务错误。`read_transaction(session)` 在正常结束时提交并清空该逻辑事务，异常时回滚；
调用方必须只执行读取。API 中所有纯 GET 读取事务改用该 helper，写入路径继续使用显式 `Session.begin()`。

普通只读接口即使不显式使用 helper，也不会取得 SQLite 写锁；helper 主要用于同一 Session 后续还要写入的依赖和
权限检查步骤。系统不对 SELECT 强制开启一致性读事务，因此轮询请求不会持有长读事务；需要单请求一致快照的操作应在
明确的只读事务边界内完成。

## 失败与兼容性

写者之间仍可能等待，但超时行为保持原样；读者不再被写者阻塞，也不会阻塞写者。PostgreSQL 不安装 SQLite 钩子，
行为和连接池配置不变。内存 SQLite 不启用文件库并发策略，测试可使用原有事务语义。

## 验证

- 一个连接持有 `BEGIN IMMEDIATE` 并写入未提交数据时，另一个 Session 的 SELECT 在远低于忙等待超时的时间内返回。
- 首次写语句和显式写事务仍产生 `BEGIN IMMEDIATE`。
- `read_transaction` 结束后，同一 Session 可以正常开始写事务。
- API、认证、成员、渠道、知识库、Wiki、GraphRAG、迁移和部署冒烟测试保持通过。

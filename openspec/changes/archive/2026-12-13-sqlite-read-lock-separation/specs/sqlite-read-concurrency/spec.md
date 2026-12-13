# SQLite 读写并发

## ADDED Requirements

### Requirement: 普通读取不取得 SQLite 写锁
系统 SHALL 让普通 SELECT 在 SQLite 文件库上保持 DB-API autocommit，不执行 `BEGIN IMMEDIATE`，且 SHALL NOT 因
另一个连接持有写锁而等待。

#### Scenario: 写构建运行期间读取状态
- **WHEN** worker 持有 `BEGIN IMMEDIATE` 写锁执行知识库或 GraphRAG 写入
- **THEN** API 的只读 Session 仍能立即返回已提交的 wiki、图谱或任务状态，不返回 `database is locked`。

#### Scenario: 隐式读取不开启写事务
- **WHEN** Session 自动开始逻辑事务后执行 SELECT
- **THEN** 引擎不向 SQLite 发送 `BEGIN IMMEDIATE`，也不持有数据库写锁。

### Requirement: 写入继续串行排队
系统 SHALL 在首次写语句和显式 `Session.begin()` 时执行 `BEGIN IMMEDIATE`，并 SHALL 使用 `busy_timeout` 等待
其他写者释放锁。

#### Scenario: 两个写者并发
- **WHEN** 一个连接已持有 SQLite 写锁
- **THEN** 另一个连接的首次写语句或显式写事务等待，而不是在未取得锁时执行写入。

### Requirement: 只读接口可安全结束读事务
系统 SHALL 为需要先读后写的 Session 提供只读事务边界；该边界正常结束时清理逻辑事务，使后续显式写事务可以开始。

#### Scenario: 权限读取后执行写入
- **WHEN** GET 或依赖先读取身份、权限或资源状态，随后同一 Session 进入显式写事务
- **THEN** 只读事务已结束，写事务正常执行，不因 SQLAlchemy 已有事务而失败。

# SQLite 读写锁分离

知识库、Wiki 和 GraphRAG 页面会频繁轮询状态，API 与 worker 又共享同一个 SQLite 文件。原有引擎把所有事务都包装为
`BEGIN IMMEDIATE`，普通读取也因此取得全库写锁；GraphRAG 等长构建持续写入时，状态轮询会和 worker 领取任务、租约续期
排队，最终以 `database is locked` 失败。

本次把读路径移出 SQLite 写锁：普通 SELECT 保持 DB-API autocommit，不开启数据库事务；首次写语句和显式
`Session.begin()` 仍使用 `BEGIN IMMEDIATE`，保证写入串行和忙等待。只读接口统一使用 `read_transaction` 结束
Session 的隐式读事务，使同一请求后续的显式写事务可以正常开始。

## 范围

- 调整 SQLite 引擎事务钩子，按语句区分读写。
- 保留 WAL、忙等待超时和单写者排队语义。
- 将 GET 接口中的纯读取事务改为 `read_transaction`。
- 补充读写并发回归测试和持久化设计说明。

## 非目标

- 不切换 PostgreSQL，也不改变 PostgreSQL 的事务和行锁行为。
- 不改变 GraphRAG 产物生成方式或任务调度并发。
- 不把 SQLite 写锁改为表级锁；SQLite 本身只支持单库单写者。

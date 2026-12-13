# 实施

- [x] 1. 记录 SQLite 读写锁分离提案、设计与规格
- [x] 2. 按语句分类开启 SQLite 写事务，普通读取保持 autocommit
- [x] 3. 为显式 `Session.begin()` 保留 `BEGIN IMMEDIATE` 写锁语义
- [x] 4. 增加 `read_transaction` 并迁移 GET 接口的纯读取事务
- [x] 5. 修复后台调度器对渠道复合主键的错误读取字段
- [x] 6. 增加读不等待写者、写仍取锁和读后再写的事务回归测试
- [x] 7. 更新架构与平台设计文档
- [x] 8. 执行 API、知识库、GraphRAG、迁移与部署冒烟验证

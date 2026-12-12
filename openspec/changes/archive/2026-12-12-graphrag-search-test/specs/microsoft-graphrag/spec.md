## ADDED Requirements

### Requirement: GraphRAG 检索测试召回

检索测试 SHALL 对微软 GraphRAG 库使用 Local Search，并返回已授权的来源片段。

#### Scenario: 测试已构建的图谱库
- **WHEN** 调用者对已就绪的微软 GraphRAG 构建执行检索测试
- **THEN** 接口返回图谱召回的原文证据或可读的降级原因。

#### Scenario: 文档过滤缩小到构建的一部分
- **WHEN** 检索测试的文档范围未覆盖可用图谱构建的所有来源
- **THEN** 接口不返回该快照的派生结果。

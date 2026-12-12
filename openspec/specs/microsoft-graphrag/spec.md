# 微软 GraphRAG 知识库

## Requirements

### Requirement: 微软 GraphRAG 索引与查询

文档库 SHALL 可启用微软 GraphRAG 模式，使用独立快照构建原生 Parquet 和 LanceDB 产物。

#### Scenario: 使用微软 GraphRAG 检索
- **WHEN** 智能体检索微软 GraphRAG 库
- **THEN** 系统仅查询授权覆盖的有效构建并提供可追溯来源。

#### Scenario: 互斥配置
- **WHEN** 用户选择微软 GraphRAG 模式
- **THEN** 该库的普通 RAG 和 Wiki 索引关闭。

### Requirement: GraphRAG 设置与详情

标准安装在受支持的 Python 版本上 SHALL 提供 Microsoft GraphRAG。

#### Scenario: 新建文档库选择 GraphRAG
- **WHEN** 用户打开新建文档库表单并选择微软 GraphRAG
- **THEN** 索引策略区域展示抽取模型和构建缓存。

#### Scenario: 查看图谱
- **WHEN** 用户打开启用图谱的知识库详情
- **THEN** 可查看构建状态和图谱，具有维护权限的用户可重新构建。

### Requirement: GraphRAG 检索测试召回

检索测试 SHALL 对微软 GraphRAG 库使用 Local Search，并返回已授权的来源片段。

#### Scenario: 测试已构建的图谱库
- **WHEN** 调用者对已就绪的微软 GraphRAG 构建执行检索测试
- **THEN** 接口返回图谱召回的原文证据或可读的降级原因。

#### Scenario: 文档过滤缩小到构建的一部分
- **WHEN** 检索测试的文档范围未覆盖可用图谱构建的所有来源
- **THEN** 接口不返回该快照的派生结果。

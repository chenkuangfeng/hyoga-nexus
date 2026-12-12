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

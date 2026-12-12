## ADDED Requirements

### Requirement: GraphRAG 设置与详情

标准安装在受支持的 Python 版本上 SHALL 提供 Microsoft GraphRAG。

#### Scenario: 新建文档库选择 GraphRAG
- **WHEN** 用户打开新建文档库表单并选择微软 GraphRAG
- **THEN** 索引策略区域展示抽取模型和构建缓存。

#### Scenario: 查看图谱
- **WHEN** 用户打开启用图谱的知识库详情
- **THEN** 可查看构建状态和图谱，具有维护权限的用户可重新构建。

## ADDED Requirements

### Requirement: GraphRAG 可观测浏览

GraphRAG 状态接口 SHALL 返回最新构建历史和构建时间信息。图谱浏览接口 SHALL 支持实体、关系、分段和社区四类分页读取，
并只暴露最新 ready 构建中调用者有权读取的数据。

#### Scenario: 查看构建历史

- **WHEN** 用户打开图谱构建状态
- **THEN** 可看到当前构建的阶段、进度、尝试次数、创建/更新时间和最近历史
- **AND** 错误构建保留稳定错误原因和重新构建入口

#### Scenario: 查看 Microsoft 原生分段

- **WHEN** 用户浏览 Microsoft GraphRAG 构建的分段
- **THEN** 接口读取原生 `text_units` 并映射来源文档
- **AND** 产物缺失时返回可读错误，不返回其他构建的数据

## MODIFIED Requirements

### Requirement: GraphRAG 可观测浏览

GraphRAG 状态接口 SHALL 返回最新构建历史和构建时间信息。图谱浏览接口 SHALL 支持实体、关系、分段和社区四类分页读取，
并只暴露最新 ready 构建中调用者有权读取的数据。Microsoft GraphRAG 浏览 SHALL 按当前操作只读取所需原生表，并复用
单表缓存；删除快照时 SHALL 清理对应缓存。构建进度 SHALL 有界记录最近几次阶段事件，并通过状态接口的构建历史返回。

#### Scenario: 查看构建历史

- **WHEN** 用户打开图谱状态
- **THEN** 可看到当前构建的阶段、进度、尝试次数、创建/更新时间和最近历史
- **AND** 错误构建保留稳定错误原因和重新构建入口

#### Scenario: 查看 Microsoft 原生分段

- **WHEN** 用户浏览 Microsoft GraphRAG 构建的分段
- **THEN** 接口读取原生 `text_units` 并映射来源文档
- **AND** 产物缺失时返回可读错误，不返回其他构建的数据

#### Scenario: 重建期间浏览旧快照

- **WHEN** 新的 GraphRAG 构建处于排队或运行状态
- **THEN** 用户仍可浏览上一份 ready 快照
- **AND** 状态轮询不会重复读取该快照的 Parquet 表

#### Scenario: 概览读取失败

- **WHEN** 图谱概览接口读取失败
- **THEN** 界面显示加载失败和重试入口，不将其显示为“尚无可用图谱”

#### Scenario: 查看最近进展

- **WHEN** 用户查看最近 GraphRAG 构建任务详情
- **THEN** 状态历史包含该任务最近几次阶段事件
- **AND** Microsoft GraphRAG 只显示实际报告的抽取分段或阶段，不伪造内部模型百分比

## ADDED Requirements

### Requirement: GraphRAG 构建超时配置

Microsoft GraphRAG 构建 SHALL 支持 `[knowledge].graph_build_timeout_seconds` 限制一次完整构建的总时长，
缺省为 `7200` 秒，`0` 表示不设整体超时。构建中的单次对话和 Embedding 请求 SHALL 使用
`[knowledge].graph_model_timeout_seconds`，缺省为 `300` 秒。整体超时 SHALL 返回包含配置项和上限的明确原因，
而不是空的 `TimeoutError`。

#### Scenario: 大型语料超过旧硬编码上限

- **WHEN** 实体抽取耗时超过 25 分钟但仍低于 `graph_build_timeout_seconds`
- **THEN** 构建继续执行，不因旧硬编码上限失败

#### Scenario: 整体构建超时

- **WHEN** 构建总时长超过 `graph_build_timeout_seconds`
- **THEN** 构建记录 `GraphBuildTimeout` 与配置上限
- **AND** 按既有后台任务退避策略重新调度

#### Scenario: 关闭整体超时

- **WHEN** `graph_build_timeout_seconds = 0`
- **THEN** 不启用整体构建超时，任务仍可通过取消、worker 停止和租约恢复结束

#### Scenario: 单次模型请求超时

- **WHEN** GraphRAG 对话或 Embedding 请求超过 `graph_model_timeout_seconds`
- **THEN** 该请求按既有模型重试策略处理，不提前使用通用 30/60 秒超时

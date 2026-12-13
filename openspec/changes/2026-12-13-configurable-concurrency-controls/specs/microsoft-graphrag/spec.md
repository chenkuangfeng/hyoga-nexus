## ADDED Requirements

### Requirement: GraphRAG 构建内部并发配置

Microsoft GraphRAG 知识库 SHALL 支持 `graph.concurrent_requests`，值为 `0` 时使用
`[knowledge].graph_concurrent_requests` 部署默认值。有效值 SHALL 限制单个 GraphRAG 构建内部同时向模型发起的请求数。

#### Scenario: 知识库覆盖内部并发

- **WHEN** 用户把 GraphRAG 知识库的内部并发设为 `4` 并重新构建
- **THEN** 构建使用 `concurrent_requests=4`
- **AND** 抽取、摘要、社区报告和 Embedding 阶段最多同时发起 4 个模型请求

#### Scenario: 使用部署默认值

- **WHEN** 知识库的内部并发为 `0`，且配置为 `[knowledge].graph_concurrent_requests = 2`
- **THEN** 构建使用 `concurrent_requests=2`

#### Scenario: 非法值或非 GraphRAG 模式

- **WHEN** 提交负数、布尔值或超过 `32` 的 GraphRAG 内部并发
- **THEN** 知识库设置接口返回校验错误，不保存配置
- **AND** 非 Microsoft GraphRAG 模式忽略该字段

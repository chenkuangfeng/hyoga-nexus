## ADDED Requirements

### Requirement: GraphRAG 与交互 Run 共享模型限流冷却

同一 worker 进程内的 GraphRAG 对话调用 SHALL 与交互 Run、子代理和压缩摘要共享同一模型 Profile 的路由冷却和自适应
并发状态。GraphRAG 遇到 `model_rate_limited` 后，后续 GraphRAG 与交互调用 SHALL 在冷却期内跳过或等待该路由；成功后
SHALL 清除冷却。GraphRAG SHALL 继续遵守模型 Profile 的可选并发上限和最小请求间隔。

#### Scenario: GraphRAG 触发限流后交互 Run 避开冷却路由

- **WHEN** GraphRAG 对话调用收到带 `Retry-After` 的 `model_rate_limited`
- **THEN** 共享注册表记录 `profile:{model_profile_id}` 的冷却
- **AND** 同一 Profile 的后续交互 Run 或 GraphRAG 调用在冷却期内不会立即再次请求该路由

#### Scenario: 后台与前台共享自适应并发

- **WHEN** GraphRAG 与交互 Run 同时使用一个配置了 `max_concurrency` 或 `min_request_interval_ms` 的模型 Profile
- **THEN** 两者共享该路由的并发槽位与请求节奏限制
- **AND** 限流后的串行试探成功后逐步恢复并发

#### Scenario: 成功响应清除冷却

- **WHEN** 处于冷却期的 GraphRAG 路由在到期后成功完成一次对话请求
- **THEN** 该路由的冷却与连续限流计数被清除

### Requirement: GraphRAG Embedding 限流恢复

GraphRAG 构建及其知识库索引使用的 Embedding 调用 SHALL 对未产生结果的暂时故障按 Native 重试策略恢复，并 SHALL
遵守与对话路由相同的 `Retry-After` 上限和共享冷却语义。重试耗尽后 SHALL 保留稳定错误原因并交给构建级退避。

#### Scenario: Embedding 临时限流

- **WHEN** GraphRAG 或知识库 Embedding 请求收到 429 或 `model_rate_limited`
- **THEN** 客户端在策略允许范围内等待并重试，不立即终止整次构建

#### Scenario: Embedding 冷却期不再发送请求

- **WHEN** 某 Embedding 模型 Profile 已处于共享冷却期
- **THEN** 新的 Embedding 调用先等待冷却或按策略失败，不向该路由发送真实请求

#### Scenario: Embedding 重试耗尽

- **WHEN** Embedding 持续限流超过重试策略
- **THEN** 错误保留 `model_rate_limited`，GraphRAG 构建按既有任务退避再次调度并展示可读失败原因

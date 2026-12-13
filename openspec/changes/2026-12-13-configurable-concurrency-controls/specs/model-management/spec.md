## ADDED Requirements

### Requirement: 模型 Profile 并发上限

模型设置 SHALL 支持在模型 Profile 的 `options.max_concurrency` 中保存可选的并发上限。值为 `0` 时 SHALL 使用
`[model].max_concurrency` 部署默认值；非零值 SHALL 限制同一 worker 进程内该模型 Profile 的同时在途请求数。

#### Scenario: 保存并应用模型并发上限

- **WHEN** 管理员在模型编辑页把并发上限设为 `4` 并保存
- **THEN** 模型设置 API 接受并持久化 `options.max_concurrency = 4`
- **AND** worker 后续调用该 Profile 时最多同时发起 4 个在途请求

#### Scenario: 使用部署默认值

- **WHEN** 模型 Profile 的并发上限为 `0`，且配置为 `[model].max_concurrency = 2`
- **THEN** 该 Profile 使用 `2` 作为静态并发上限

#### Scenario: 非法值

- **WHEN** 提交负数、布尔值或超过 `1024` 的并发上限
- **THEN** 模型设置 API 返回校验错误，不保存配置

## ADDED Requirements

### Requirement: GraphRAG 输出预算耗尽诊断与快速失败

Microsoft GraphRAG 构建 SHALL 区分推理耗尽输出预算与普通空响应。正文为空且 `finish_reason` 为
`length` 或 `max_tokens` 时，系统 SHALL 使用 `model_output_exhausted` 并保留模型、输出上限、推理字符数和
finish reason 用于诊断。

一次构建内首次记录到模型完成或 Embedding 错误后，后续同类调用 SHALL 立即失败，不得继续为剩余分片重复
访问模型。`model_output_exhausted` SHALL 作为确定性配置问题使构建直接失败，并提示选择非推理抽取模型或
降低思考强度；系统不得使用相同模型和参数自动重试该构建。

#### Scenario: 推理模型耗尽输出预算

- **WHEN** 抽取调用返回 `finish_reason=length` 或 `max_tokens`，正文为空且存在推理内容
- **THEN** 构建记录 `model_output_exhausted`，日志包含输出上限和推理字符数
- **AND** 错误提示用户更换非推理抽取模型或将思考强度设为 `none`/`minimal`

#### Scenario: 首次模型错误后快速失败

- **WHEN** GraphRAG 构建中的一次完成或 Embedding 调用已经失败
- **THEN** 同一构建后续调用立即返回同一稳定原因，不再逐一处理剩余分片

#### Scenario: 输出耗尽不重复自动重试

- **WHEN** 构建因 `model_output_exhausted` 结束
- **THEN** 构建标记为失败并保留可读原因，不以相同模型和参数继续自动重试

#### Scenario: 普通空响应保持原有分类

- **WHEN** 模型返回空正文但没有触发输出上限
- **THEN** 继续使用 `model_empty_response`，不误报为推理预算耗尽

# GraphRAG 输出预算耗尽诊断与快速失败

Microsoft GraphRAG 抽取实体时，如果抽取模型是推理模型，可能把全部输出预算用于推理内容，返回
`finish_reason=length`、正文为空、推理字符数很大的响应。当前调用只把它当作通用的
`model_empty_response`；GraphRAG 又会捕获单个分片的异常并继续处理剩余分片，最终要遍历完整语料才失败。
构建任务随后还会按相同模型和参数重试。

本次变更让这类响应成为明确、可操作的构建失败：

- 正文为空且 `finish_reason` 为 `length` 或 `max_tokens` 时，使用 `model_output_exhausted`，并在日志中保留
  finish reason、推理字符数和输出上限。
- 一次 GraphRAG 构建内，任一模型调用失败后，后续调用立即失败，不再为每个分片重复等待同一个错误。
- `model_output_exhausted` 被视为确定性的模型能力与配置不匹配，构建直接失败并提示选择非推理抽取模型，或在
  模型配置中将思考强度设为 `none`/`minimal`，不自动用相同模型重试。

## 非目标

- 不自动切换模型、自动修改模型配置或自动提高输出预算。
- 不改变限流、超时、租约和已有任务退避策略。
- 不改变 GraphRAG 产物格式、授权范围或已就绪快照的可见性。

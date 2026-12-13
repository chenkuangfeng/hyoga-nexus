# 设计

## 错误分类

`knowledge_completer` 收集正文、`finish_reason` 和推理字符数。正文为空时：

- `finish_reason` 为 `length` 或 `max_tokens`：抛出 `model_output_exhausted`，并记录
  `diagnosis=output_budget_exhausted`、模型、输出上限和推理字符数。
- 其他情况：继续抛出 `model_empty_response`，保留原有的通用空响应语义。

这样运维可以直接从日志区分“推理耗尽预算”和“供应商返回空内容”，前者应调整抽取模型或思考强度。

## 构建内快速失败

GraphRAG 的原生抽取器按分片捕获异常并继续处理。Nexus 侧只要记录到任一完成或 Embedding 错误，最终就会让
整个构建失败，因此继续调用剩余分片没有收益，只会放大等待时间和模型费用。

构建开始时创建一个可变的 `fatal` 状态，并通过 `ContextVar` 提供给 GraphRAG 的子任务。`Completion` 和
`Embedding` 在调用前检查该状态；首次错误写入稳定原因后，后续调用直接抛出同一原因，不再访问模型。
构建结束时重置状态，避免影响其他构建或 Local Search。

## 永久失败与提示

构建结束后如果错误列表包含 `model_output_exhausted`，`microsoft.build` 抛出
`InvalidConfiguration`。该方法属于平台的永久错误，现有构建调度会把构建标记为 `failed`，不再用相同模型和
参数自动重试。错误文本提示：

- 为该知识库选择非推理抽取模型；或
- 在模型配置中把思考强度设为 `none`/`minimal` 后重新构建。

其他模型错误继续使用原有的 `RuntimeError` 与任务退避重试，不改变限流恢复行为。

## 兼容性

不新增数据库列、配置项或接口字段。构建状态页面继续读取 `error` 展示失败原因；已有构建需要重新构建后才会
使用新的错误分类和快速失败行为。

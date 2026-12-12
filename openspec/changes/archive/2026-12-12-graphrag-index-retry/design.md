# 设计

`knowledge_completer` 是 GraphRAG 构建访问对话模型的组合入口。它目前直接调用 `create_model`
并收集流式响应，没有经过 Native 的 `RetryModel`，因此单次 429 会写入 GraphRAG 的错误集合并终止构建。

本次在该入口使用默认 `NativePolicy` 包装 `RetryModel`：

- 仅在尚未产生文本或工具输出时重试，避免重复已输出的内容。
- 对 `model_rate_limited` 使用专用重试次数、指数退避、供应商 `Retry-After` 和 Jitter。
- 重试仍受 GraphRAG 构建的整体超时约束；重试耗尽后错误继续由 `microsoft.build` 汇总，构建任务按既有
  `MAX_ATTEMPTS` 与退避再次调度。
- 仍保留 `background_limiter` 的按模型后台并发上限，避免后台构建与交互式 Run 无界争用。

该调整只影响 worker 中 GraphRAG 的对话模型调用，不改变 API、数据库模型或 GraphRAG 原生产物。

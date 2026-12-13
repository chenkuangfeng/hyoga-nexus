# GraphRAG 与 Run 共享模型限流冷却

GraphRAG 的每次对话调用虽然已经使用 `RetryModel`，但每次调用都会创建独立的 `CooldownRegistry`，而且 Embedding
调用没有重试包装。结果是交互 Run 已经发现某个模型 Profile 正在限流时，同一 worker 中排队或并发的 GraphRAG 构建
仍可能立即再次请求同一个模型；GraphRAG 自身的一次 429 也不会让后续任务避开冷却窗口。Embedding 遇到 429 则直接
失败当前构建，只能依赖构建级重试重新执行整段工作。

本次调整让 worker 进程内的交互 Run、子代理、压缩摘要、GraphRAG 对话与 Embedding 共享同一份路由冷却和自适应并发
状态。GraphRAG 对话复用 `RoutedModel` 的路由键、静态并发/节奏限制和冷却跳过语义；知识库与 GraphRAG 的 Embedding 客户端
增加与 Native 一致的限流重试、`Retry-After` 等待和冷却状态。模型调用重试耗尽后仍保留稳定原因，并交给既有构建级
退避与任务队列处理。

## 范围

- worker 进程级 `CooldownRegistry` 的创建与注入。
- GraphRAG 对话调用的 `RoutedModel` + `RetryModel` 组合。
- 知识库与 GraphRAG Embedding 客户端的限流重试和共享冷却。
- 相关规格、模块文档与回归测试。

## 非目标

- 不新增知识库级备用模型配置；GraphRAG 当前配置的单一模型仍作为唯一路由。未来增加备用模型时可直接复用同一
  `RoutedModel` 路由链。
- 不实现 RPM/TPM 令牌桶或跨 worker 进程的冷却共享；进程级状态与现有 Run 冷却语义一致。
- 不改变 GraphRAG 产物格式、权限、快照可见性或构建级重试次数。

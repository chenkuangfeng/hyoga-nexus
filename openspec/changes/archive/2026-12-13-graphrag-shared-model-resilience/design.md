# 设计

## 进程级冷却

worker 在 `nexus_worker.model_routing` 中维护一个进程级 `CooldownRegistry`。`run_async` 把它注入所有 Run；
`knowledge_index` 在 GraphRAG 对话和 Embedding 调用中取得同一个实例。路由键优先使用
`profile:{model_profile_id}`，与交互 Run 的 `configured_routing` 完全一致，因此同一模型 Profile 的限流冷却、
自适应并发上限和静态 `max_concurrency` / `min_request_interval_ms` 在前后台之间共享。

注册表本身不保存凭据，内部使用线程锁，后台作业线程和 worker 事件循环可以共同访问。该共享仅限单个 worker 进程；
多进程部署仍由各进程独立收敛，和现有 Run 冷却语义一致。

## GraphRAG 对话路由

`knowledge_completer` 仍按知识库创建者自己的凭据执行授权，但构造顺序改为：

```text
owner_model_call -> RoutedModel(单一路由) -> RetryModel -> GraphRAG Completion
```

`RoutedModel` 使用共享冷却、Profile 路由键和 Profile 的并发/节奏限制；`RetryModel` 继续负责有界退避、供应商
`Retry-After` 和 Jitter。当前知识库图谱配置只有一个 `graph.model_id`，因此路由链只有一个节点；不伪造备用模型。
一旦该 Profile 处于冷却，后续 GraphRAG completion 会在发起真实请求前等待或失败，而不是持续冲击上游。

`background_limiter().aslot(model_name)` 仍包在最外层，保留 `[model_limits].max_background_per_model` 的主动并发
限制。冷却、重试和主动并发限制是三层独立约束，任何一层都不会绕过另外两层。

## Embedding 重试

新增 `RetryEmbedder`，与 `RetryModel` 复用相同的重试预算、限流专用退避、`Retry-After` 上限和共享冷却：

- 每次真实请求前检查路由冷却；仍在冷却中时先按退避等待，不发送请求。
- `model_rate_limited` 写入共享注册表并触发 AIMD 串行试探；成功后清除该路由冷却。
- `model_provider_unavailable`、`model_timeout` 使用普通重试预算；永久错误和超长 `Retry-After` 立即抛出。
- 客户端仍由调用方在 `finally` 中关闭，不改变连接池所有权。

知识库 Embedding 工厂只在 `knowledge.embedding` 与 `knowledge.graphrag` 构建目的下返回该包装器；交互检索
（`knowledge.query` / `knowledge.graphrag.query`）仍直接使用底层客户端并快速失败降级。模型设置页的连接测试同样
直接使用底层客户端，避免用户点击“测试连接”时被后台重试策略长时间占用。

## 错误与可观测性

重试耗尽后抛出的仍是脱敏 `RuntimeFault`。GraphRAG 的 `Completion` 继续把稳定 code 写入错误集合并保留到构建状态；
构建级 `MAX_ATTEMPTS` 与退避不变。已有 `model.retrying` / `model.routed` 事件仍由 Runtime 层发出，后台任务不新增
数据库列或事件类型。

## 验证

- GraphRAG 429 后，共享注册表中 `profile:{id}` 的冷却时间大于零。
- 同一冷却键存在时，Embedding 包装器不调用底层客户端即可返回 `model_rate_limited`。
- Embedding 首次 429、第二次成功时只发起两次请求，成功后冷却被清除。
- 既有 GraphRAG 构建、Run 限流、SQLite 读并发和知识库浏览测试不回归。

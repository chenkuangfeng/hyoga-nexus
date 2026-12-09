# 提案：模型限流弹性恢复与跨 Run 共享冷却

## 背景与问题

在实际运行中，当上游模型返回 `model_rate_limited`（HTTP 429 / `rate_limit_error` / `rate_limit_exceeded`）时，Native Run 仍很容易直接中断，主要受限于以下五个缺陷：

1. **故障转移被主模型 `Retry-After` 阻断**：`RoutedModel` 在切换到下一个备用模型前会先对当前模型的 `Retry-After` 执行 `wait_for_retry`。当主模型 `Retry-After` 超过上限时，直接设置 `recovery_blocked=True` 抛错，导致空闲的备用模型完全未被尝试；即使未超上限，切流前也要白等主模型的冷却时间。
2. **限流退避窗口过短且无抖动**：默认 `model_retries=2` 与 `retry_delay_seconds=1` 仅覆盖 `1s + 2s = 3s`，难以跨越常见的 15s–60s RPM/TPM 窗口；同时缺少随机 Jitter，并发 Run/子代理撞限流后会同步重试形成惊群。
3. **退避等待吞噬单次模型请求超时**：`collect_response` 将 `model_timeout_seconds` 套在 `RetryModel.stream()` 外层，限流退避等待与模型推理共享同一超时，等待 40s 后模型稍慢就会误触发 `model_timeout`。
4. **限流重试提前打光 Run 请求尝试预算**：`AttemptCounter` 默认上限为 `max_rounds * (model_retries + 1)`，限流重试若频繁发生，可能在任务尚未完成时就以 `budget_exhausted`（`max_model_attempts`）终止。
5. **缺少进程级共享冷却与可观测性**：`RoutedModel` 每次 Run 独立构造，同一 Worker 上的并发 Run、子代理（`SubagentRunner`）和上下文压缩模型（`compaction_model`）不共享限流冷却状态，继续撞向已限流的模型；退避和切流期间也没有发出可观测事件。

## 目标与变更范围

本次变更为 Native 模型调用链补齐全部三层限流韧性保障（传输重试与路由修复、Worker 级共享冷却与自适应并发治理、Run 级持久化暂停与延迟续跑），在不破坏既有安全、授权、预算和“已输出不重放”不变量的前提下，最大程度保证遇到 `model_rate_limited` 时 Run 不中断：

1. **节点级共享冷却与自适应并发门控（`CooldownRegistry`）**：在 `nexus_runtimes.native.models.cooldown` 提供无平台依赖、非全局单例的进程内冷却与并发控制器；由 Worker 进程入口创建并依赖注入到主模型路由、子代理和压缩摘要模型，按 `profile_id` 共享冷却时间、连续限流计数、可选静态并发/最小请求间隔（`max_concurrency` / `min_request_interval_ms`），以及 429 触发后的自适应 AIMD 并发收敛（冷却恢复时先串行试探再逐步放开，防止惊群）；路由选择遇到当前饱和节点时优先切向空闲备用节点。
2. **`RoutedModel` 切流优先、单节点隔离冷却**：
   - 节点返回 `model_rate_limited`（或其他带 `Retry-After` 的可重试错误）时，只标记该节点进入冷却并**立即切流**到下一个未冷却的候选节点，不再在切流前 `sleep` 或用单节点 `recovery_blocked` 阻断备用节点；
   - 仅当所有候选节点都处于冷却中或全部失败时，汇总最早可恢复时间交由外层 `RetryModel` 等待或终止；
   - 粘性回归主模型（`spring_back_seconds`）到期时，仅在主模型已离开冷却期时才切回；
   - 每次真正发出上游请求前通过绑定的 `AttemptCounter` 触发 `begin_attempt`（保证 `model.attempt` 权限复核不漏检，且全节点冷却跳过发请求时不空耗计数）。
3. **`RetryModel` 限流专属退避、Jitter 与单次请求超时解耦**：
   - 区分 `model_rate_limited` 与普通传输故障：在管理员未显式关闭重试（`model_retries > 0`）时，限流采用更充足的默认重试次数（`rate_limit_retries=6`）、更长单次等待上限（`rate_limit_max_retry_delay_seconds=120`）以及本地指数退避随机 Jitter（遵循供应商 `Retry-After` 最小等待不缩短）；
   - 将 `model_timeout_seconds` 下沉到每次真实上游请求，退避等待不消耗单次模型超时，但仍严格受 Run 的 `max_seconds` 和取消令牌 `token` 控制；
   - 为 `AttemptCounter` 增加按需限流尝试补偿（仅当未设显式 `max_model_attempts` 且实际收到 `model_rate_limited` 时，给予有界额外尝试额度），同时保留每次真实请求发 `model.attempt` 做权限复核；
   - 在退避等待与切流时发出结构化、脱敏的 `model.retrying` 与 `model.routed` 事件。
4. **压缩摘要模型接入限流重试与共享冷却**：`compaction_model` 复用共享 `CooldownRegistry` 和 `RetryModel`，避免摘要阶段因短暂 429 降级，同时向同 Worker 的其他 Run 同步冷却信号。
5. **Run 级持久化暂停与延迟续跑（Durable Rate-Limit Deferral）**：
   - 当内存限流重试全部耗尽或遭遇超长 `Retry-After` 窗口（且尚未产生任何输出）时，在支持持久化延迟的 `DurableRuntimeStore` 下不直接标记 Run 失败；
   - 回退本轮未完成回合计数、持久化 `RuntimeProgress`（含 `rate_limit_deferrals` 计数）、发出 `run.rate_limit_deferred` 事件，并将 Run 状态从 `running` 安全退回 `queued`、归还会话账本 `SessionAdmissionRecord` 为 `queued` 保持 FIFO 队头不丢且兼容 Worker 重启；
   - 重新激活 `OutboxRecord` 并设置 `available_at = now + defer_seconds`，释放 Worker 并发槽位，到点后由 Worker 自动重新领取并无缝续跑，且在冷却排队期间仍支持用户随时取消、不会触发 Watchdog 假卡死告警。

## 非目标

- 不引入外部 Redis/跨机器分布式冷却协调。
- 不放宽既有安全边界：已输出文本或工具调用后的部分流失败绝不重试、切流或延迟重放；认证、权限、额度不足、上下文超限与显式请求拒绝绝不重试或延迟；事件和异常不暴露供应商原文、URL 或凭据。
- 不新增数据库表、迁移或破坏性 API/前端配置变更（多 Key/多渠道通过既有加密凭据 + 多 `ModelProfileRecord` + `fallback_models` 组合实现）。

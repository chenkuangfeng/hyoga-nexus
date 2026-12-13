# Spec: model-rate-limit-resilience

## Requirements

### Requirement: 节点级共享冷却表（CooldownRegistry）
系统必须在 Runtime 模型层提供无平台依赖、可依赖注入的节点冷却注册表 `CooldownRegistry`，用于在同进程多 Run、子代理和上下文压缩任务之间共享模型限流冷却状态。

#### Scenario: 跨 Run 共享限流冷却跳过已限流节点
- **GIVEN** Worker 进程内两个并发或先后执行的 Run 共享同一个 `CooldownRegistry`，且配置了相同的主模型与备用模型
- **WHEN** Run A 调用主模型收到 `model_rate_limited`（带 `Retry-After` 或触发本地限流冷却）
- **THEN** 主模型对应的路由键进入冷却状态
- **AND** Run B 在冷却期内发起模型请求时直接跳过处于冷却中的主模型，优先使用未冷却的备用模型

#### Scenario: 节点成功响应后解除冷却
- **GIVEN** 某个路由键曾因 `model_rate_limited` 进入冷却并累计连续限流计数
- **WHEN** 冷却到期后该路由键上的请求成功完成
- **THEN** 该路由键的冷却状态和连续限流计数被清除

### Requirement: 路由级自适应并发与节奏门控
`CooldownRegistry` 必须支持按路由键的异步并发控制与最小请求间隔平滑，并在节点收到 `model_rate_limited` 后启用自适应并发收敛（AIMD），避免多并发 Run 在冷却结束瞬间同时冲击上游；当某节点饱和且存在未冷却、未饱和的备用节点时，`RoutedModel` 优先切流到空闲备用节点。

#### Scenario: 429 恢复期串行试探防惊群，成功后逐步放开
- **GIVEN** 某路由键刚收到 `model_rate_limited` 且冷却期刚结束
- **WHEN** 多个并发请求同时到达该路由键
- **THEN** 注册表将并发收敛为 1 串行试探，首个请求成功后逐步放大并发上限直至恢复

#### Scenario: 静态并发上限与饱和切流
- **GIVEN** 主模型路由配置了 `max_concurrency=1` 且当前已有 1 个在途请求，同时存在空闲未冷却备用模型
- **WHEN** 第二个并发请求进入 `RoutedModel`
- **THEN** 第二个请求直接切流到空闲备用模型，不阻塞等待主模型释放

### Requirement: Run 级持久化暂停与延迟续跑（Durable Rate-Limit Deferral）
当内存限流重试耗尽或遇到超长 `Retry-After` 窗口（且本回合未产生可见输出或工具调用）时，运行在持久化存储上的 Native Run 必须保存进度并将状态安全退回 `queued`，延迟重排 Outbox 投递与会话准入账本，到点后由 Worker 自动无缝续跑而不中断 Run。

#### Scenario: 长限流自动暂停并在冷却后无缝续跑完成
- **GIVEN** 持久化运行的 Native Run 在某回合模型调用前持续遭遇 `model_rate_limited` 并耗尽内存重试
- **WHEN** 本回合尚未产生任何输出且延迟次数未达 `rate_limit_max_deferrals`
- **THEN** 本回合未完成的回合计数回退、进度持久化、发出 `run.rate_limit_deferred` 与 `run.queued` 事件
- **AND** Run 状态回到 `queued`、Outbox 重新排期至 `available_at = now + defer_seconds`、会话准入归还为 `queued` 保持 FIFO 队头
- **AND** 到期后 Worker 重新领取该 Run，从断点回合继续执行直至 `completed`，不重放先前已完成的工具调用

#### Scenario: 超过最大延迟次数或超过最大允许 Retry-After 时明确失败
- **GIVEN** Run 已达到 `rate_limit_max_deferrals` 上限，或供应商返回超出 `rate_limit_max_defer_seconds` 的 `Retry-After`
- **WHEN** 再次遭遇不可在内存窗口恢复的 `model_rate_limited`
- **THEN** Run 以 `failed`（`error_code='model_rate_limited'`）明确结束，不无限延期

#### Scenario: 延迟排队期间支持随时取消
- **GIVEN** Run 因限流处于 `queued` 延迟等待续跑状态
- **WHEN** 用户发起取消请求
- **THEN** Run 立即转为 `cancelled` 且 Outbox 投递被关闭，不再续跑

### Requirement: 限流退避与单次模型请求超时解耦
当模型经过 `RetryModel` 包装时，单次模型请求超时（`model_timeout_seconds`）必须仅作用于单次真实上游请求，不得把限流退避等待时间计入单次模型请求超时；同时退避等待必须继续受 Run 活跃总时长预算（`max_seconds`）与取消令牌（`CancellationToken`）约束。

#### Scenario: 限流退避不挤压下一次真实推理超时
- **GIVEN** `model_timeout_seconds` 较短且 Run 总时长 `max_seconds` 充足
- **WHEN** 第一次请求收到 `model_rate_limited` 并经历较长退避等待后发起第二次请求，第二次请求本身耗时小于 `model_timeout_seconds`
- **THEN** 第二次请求成功完成，不因累计退避时间误报 `model_timeout`

#### Scenario: 取消信号与 Run 总超时仍可打断退避等待
- **GIVEN** 请求正在执行限流退避等待
- **WHEN** Run 取消令牌触发或 `max_seconds` 到期
- **THEN** 退避等待立即中断，Run 以 `cancelled` 或 `budget_exhausted`（`max_seconds`）结束

### Requirement: 限流重试与切流可观测事件
当发生可重试退避等待或模型故障转移时，Runtime 必须通过可选观察者发出脱敏的结构化事件 `model.retrying` 与 `model.routed`。

#### Scenario: 记录重试与切流事件但不泄漏供应商正文或凭据
- **GIVEN** Run 编排器绑定了事件观察者
- **WHEN** 主模型返回 `model_rate_limited` 后切换到备用模型，或在所有节点限流后进入退避等待
- **THEN** 持久事件流分别记录 `model.routed` 与 `model.retrying`，仅包含回合号、原因码、节点索引/尝试序号与等待秒数，不含供应商响应正文、URL 或凭据

### Requirement: RoutedModel 切流优先与单节点冷却隔离
`RoutedModel` 在未产生可见输出或工具调用前遇到 `model_rate_limited`（或其他带 `Retry-After` 的可重试故障）时，不得在切换到下一个可用备用模型前等待前一个节点的 `Retry-After`，也不得因单个节点的 `Retry-After` 超过上限而阻断其他未冷却的备用模型。

#### Scenario: 主模型返回超长 Retry-After 时立即切换备用模型
- **GIVEN** `RoutedModel` 配置了主模型和可用的备用模型，且 `max_retry_delay_seconds=1`
- **WHEN** 主模型在未输出前返回 `model_rate_limited` 且 `retry_after=100`
- **THEN** 主模型被标记冷却，`RoutedModel` 立即尝试备用模型并成功返回，不等待 100 秒也不设置全局 `recovery_blocked`

#### Scenario: 所有候选节点均返回超长 Retry-After 时保留 recovery_blocked 保护
- **GIVEN** `RoutedModel` 的全部候选节点（含单节点配置）均返回 `model_rate_limited` 且最小 `retry_after` 大于允许的最大等待上限
- **THEN** 外层 `RetryModel` 标记 `recovery_blocked=True` 并终止重试，不缩短供应商要求的最小等待时间

#### Scenario: 粘性回归主模型遵守冷却状态
- **GIVEN** `RoutedModel` 已切至备用模型且已过 `routing_spring_seconds`
- **WHEN** 主模型仍处于冷却表中未到期状态
- **THEN** 本次请求继续使用可用备用模型，待主模型冷却结束后再试探回归

### Requirement: RetryModel 限流专属退避与按需尝试预算保护
当 `model_retries > 0` 时，`RetryModel` 对 `model_rate_limited` 使用更宽的限流重试次数与等待上限，并对无 `Retry-After` 的本地指数退避添加随机 Jitter；同时通过 `AttemptCounter` 的有界限流补偿避免短暂 429 提前打光未设显式 `max_model_attempts` 的 Run 预算，且每次真实上游请求前仍必须触发 `begin_attempt`（发出 `model.attempt`）。

#### Scenario: 连续多次 429 在限流重试窗口内自动恢复
- **GIVEN** `model_retries=2`（默认值），未显式禁用重试
- **WHEN** 上游连续返回 4 次 `model_rate_limited` 后第 5 次成功
- **THEN** `RetryModel` 在限流重试预算内完成退避并成功返回，Run 不中断

#### Scenario: 显式关闭重试时仍尊重 model_retries=0
- **GIVEN** 策略显式配置 `model_retries=0`
- **WHEN** 上游返回 `model_rate_limited`
- **THEN** `RetryModel` 不再执行额外重试，直接返回 `model_rate_limited`

### Requirement: 部署级模型并发默认值

模型路由 SHALL 支持 `[model].max_concurrency` 作为进程级冷却注册表的默认静态并发上限；模型 Profile 的非零
`max_concurrency` SHALL 覆盖该默认值。该设置 SHALL 继续与 429 冷却和 AIMD 自适应并发共同生效。

#### Scenario: 全局默认与 Profile 覆盖

- **WHEN** 部署配置 `[model].max_concurrency = 2`，且某 Profile 未设置并发上限
- **THEN** 该 Profile 的静态并发上限为 `2`
- **AND** 另一个设置 `max_concurrency = 4` 的 Profile 使用 `4`

#### Scenario: 配置缺省

- **WHEN** 配置文件和 Profile 都没有设置并发上限
- **THEN** 不启用静态并发上限，仅保留现有 429 冷却与 AIMD 行为

# 设计文档：模型限流弹性恢复与跨 Run 共享冷却

## 1. 模块与边界

保持 `core` → `runtimes` → `apps/worker` 的单向依赖，不引入模块级全局可变状态：

- `packages/core/src/nexus_core/native/policy.py`：在 `NativePolicy` 中新增 `ClassVar` 内部限流守卫常数（`rate_limit_retries = 6`、`rate_limit_retry_delay_seconds = 2.0`、`rate_limit_max_retry_delay_seconds = 120.0`、`rate_limit_jitter_ratio = 0.25`、`rate_limit_max_deferrals = 6`、`rate_limit_defer_base_seconds = 30.0`、`rate_limit_max_defer_seconds = 300.0`）。
- `packages/core/src/nexus_core/runtime/outcomes.py`：`RuntimeOutcome.status` 新增 `'queued'`，新增可选字段 `defer_seconds: float | None = None`。
- `packages/runtimes/src/nexus_runtimes/native/models/cooldown.py`（新增）：`CooldownRegistry` 进程内冷却与自适应并发/节奏控制器（AIMD 并发收敛 + 可选静态并发上限 + 最小请求间隔）。
- `packages/runtimes/src/nexus_runtimes/native/models/routing.py`：`RoutedModel` 升级为切流优先、单节点隔离冷却、饱和避让与每节点独立超时。
- `packages/runtimes/src/nexus_runtimes/native/models/retry.py`：`RetryModel` 升级为限流专属退避 + Jitter、单次请求超时下沉与 `model.retrying` 事件。
- `packages/runtimes/src/nexus_runtimes/native/engine/turn.py` 与 `orchestrator.py`：单次超时解耦、`AttemptCounter` 有界限流补偿、观察者绑定，以及未输出前长限流的 Run 级延迟续跑决策。
- `packages/platform/src/nexus_platform/runs/{state.py,completion.py,store.py,session_ledger.py}`：允许 `RUNNING -> QUEUED` 安全转换、`DurableRuntimeStore` 声明 `supports_rate_limit_deferral = True` 并在 `queued` 时重排 `OutboxRecord.available_at` 且将 `SessionAdmissionRecord` 归还为 `queued`（保持 FIFO 队头且跨重启安全）。
- `apps/worker/src/nexus_worker/{models.py,native.py,__main__.py}`：进程级 `CooldownRegistry` 装配、读取模型 `options` 中的并发/间隔提示并透传至主模型、子代理与压缩摘要模型。

## 2. 冷却键与冷却策略（`CooldownRegistry`）

### 2.1 冷却键规则

在 `apps/worker/src/nexus_worker/models.py` 中，优先使用 `f'profile:{model_profile_id}'` 作为路由键（无 `model_profile_id` 时回退 `f'cred:{credential.id}:model:{model_name}'` 或 `f'model:{model_name}'`）：
- 零额外 DB 查询即可在主模型、备用模型、子代理和压缩摘要模型之间保持 100% 键一致；
- 不同模型 Profile（即使同 API Key 下不同模型，或同模型多 Key 渠道池）天然独立冷却，不互相误伤。

### 2.2 状态转换与防泄漏

- `remaining(key) -> float`：返回 `max(0.0, cooldown_until - clock())`。
- `record_rate_limit(key, *, retry_after, base_delay, max_delay) -> float`：
  - 若上次限流距今超过 `max(60.0, max_delay * 2)`，重置 `streak = 1`，否则 `streak = min(streak + 1, 16)`；
  - 若供应商提供 `retry_after`（大于 0），采用 `delay = retry_after`，否则 `delay = min(max_delay, base_delay * (2 ** (streak - 1)))`；
  - 更新 `cooldown_until = max(existing_until, now + delay)`（单调不缩短），返回 `cooldown_until - now`。
- `mark(key, delay)`：用于带 `retry_after` 的其他暂态错误，单调延长 `cooldown_until`。
- `clear(key)`：请求成功后移除该键，清零 `streak`。
- 容量保护：条目数超过 1024 时先清理所有已过期条目，再按最早到期顺序裁剪，防止长运行进程内存增长。

### 2.3 自适应并发与请求节奏门控

- `CooldownRegistry.acquire(key, *, max_concurrency=0, min_interval_seconds=0.0)` 为每个路由键提供可取消的异步并发与节奏门控：
  - 静态并发上限来自模型 Profile `options.max_concurrency`（可选正整数）或注册表默认值；最小请求间隔来自 `options.min_request_interval_ms / 1000`（可选正数）。
  - **AIMD 自适应并发**：当某路由键收到 `record_rate_limit` 时，自动激活 `adaptive_limit = 1`（串行试探），防止冷却到期瞬间多个并发 Run 同时撞击触发二次 429；每次 `clear(key)`（请求成功）将 `adaptive_limit` 加倍（`1 -> 2 -> 4 -> 解除`）。
  - 有效并发上限为所有已启用上限（静态与自适应）的最小值；`is_saturated(key, max_concurrency=...)` 允许 `RoutedModel` 在某节点已饱和且存在空闲未冷却备用节点时优先切流。

## 3. `RoutedModel` 路由与冷却协作

1. **Spring-back 检查**：若 `self.current != 0` 且 `clock() - self.switched_at >= self.spring`，仅当 `cooldowns.remaining(keys[0]) <= 0` 时重置 `self.current = 0` 并发出 `model.routed(reason='spring_back')`。
2. **遍历候选节点**：从 `base = self.current` 起按环形顺序检查所有节点，跳过 `cooldowns.remaining(key) > 0` 的冷却中节点：
   - 构造客户端前（仅在真正尝试发送前）调用 `await attempts.begin_attempt()`（若已绑定）；
   - 若传入 `attempt_timeout`，将该候选节点的流读取包在 `asyncio.timeout(attempt_timeout)` 内，超时且本层到期时转为 `ModelFault('model_timeout', output_started=emitted, details={'reason': 'model_timeout', 'limit': attempt_timeout})`；
   - 成功完成时：`cooldowns.clear(key)`，更新 `self.current = index`，若 `index != base` 更新 `self.switched_at = clock()` 并发出 `model.routed`；
   - 失败时：
     - `exc.output_started` 为 True：严禁重试/切流，把 `self.current` 指向下一节点供后续请求使用，立刻重抛；
     - `exc.code not in RETRYABLE` 或 `exc.recovery_blocked`：立刻重抛；
     - `exc.code == 'model_rate_limited'`：调用 `cooldowns.record_rate_limit(...)` 标记该节点冷却，保存 `last_fault = exc`，**直接继续尝试下一个未冷却节点**（绝不在此处 `sleep`）；
     - 其他可重试错误：若携带 `exc.retry_after`，调用 `cooldowns.mark(key, exc.retry_after)`；保存 `last_fault = exc`，直接继续尝试下一个未冷却节点。
3. **所有节点均失败或全部处于冷却中**：
   - 计算所有候选节点当前最小剩余冷却时间 `min_wait = min(cooldowns.remaining(k) for k in self.keys)`；
   - 若至少发过一次请求且 `last_fault` 存在：
     - 若 `all(cooldowns.remaining(k) > 0 for k in self.keys)`，把 `last_fault.retry_after` 设为 `min_wait`（且若所有节点的 `retry_after` 均来自供应商且 `min_wait > max_retry_delay`，留给外层 `wait_for_retry` 判断 `recovery_blocked`）；
     - 重抛 `last_fault`；
   - 若一开始所有节点都在冷却中（0 次发送）：抛出 `ModelFault('model_rate_limited', retry_after=min_wait)`，交由外层 `RetryModel` 等待（不空耗 `AttemptCounter`）。

## 4. `RetryModel` 退避、Jitter 与超时解耦

### 4.1 重试上限与延迟规则

为了兼顾生产高可用与既有测试/管理员策略兼容性：
- 当 `policy.model_retries == 0`：表示显式关闭一切传输重试，限流重试上限同样为 `0`。
- 当 `policy.model_retries > 0`：
  - 普通可重试故障（`model_timeout`、`model_provider_unavailable`）：最多重试 `policy.model_retries` 次，退避 `policy.retry_delay_seconds * (2 ** attempt)`，单次上限 `policy.max_retry_delay_seconds`。
  - 限流故障（`model_rate_limited`）：
    - 最大重试次数：`max(policy.model_retries, policy.rate_limit_retries)`；
    - 退避基数：若 `policy.retry_delay_seconds == 0`（如单测零等待覆写），基数为 `0`；否则取 `max(policy.retry_delay_seconds, policy.rate_limit_retry_delay_seconds)`；
    - 单次等待上限：若 `policy.max_retry_delay_seconds` 被显式覆写为非默认值（`!= NativePolicy.max_retry_delay_seconds`），遵循显式值；否则取 `max(policy.max_retry_delay_seconds, policy.rate_limit_max_retry_delay_seconds)`（默认 `120s`）。
- **Jitter**：
  - 存在供应商 `exc.retry_after` 时：严格遵守供应商最小值（绝不缩短，保持 `delay = exc.retry_after`；超过上限时标记 `exc.recovery_blocked = True` 并抛错）；
  - 不存在 `exc.retry_after` 且本地 `default_delay > 0` 时：应用对称抖动 `delay = min(maximum, default_delay * uniform(1 - jitter, 1 + jitter))`。

### 4.2 独立单次请求超时

- `RetryModel` 暴露 `supports_attempt_timeout = True` 与 `stream_with_timeout(request, attempt_timeout)`：
  - 若内层模型支持 `stream_with_timeout`（如 `RoutedModel`），直接透传 `attempt_timeout`，使每个候选节点各自享有完整的单次请求超时；
  - 否则由 `RetryModel` 用 `asyncio.timeout(attempt_timeout)` 包住内层单次 `stream(request)`，仅在本次 `attempt_deadline.expired()` 时转换为带 `details={'reason': 'model_timeout', 'limit': attempt_timeout}` 的 `ModelFault('model_timeout', output_started=emitted)`；
  - `wait_for_retry` 在单次超时块外执行，因此限流退避不会挤压下一次推理时间，但仍受外层 `RunOrchestrator` 的 `run_deadline`（`budget.max_seconds`）和 `_ChunkReader` 的 `token` 取消控制。

### 4.3 `AttemptCounter` 按需限流尝试补偿

- `AttemptCounter(progress, store, limit, *, rate_limit_extra=0)`：
  - 当 `budget.max_model_attempts > 0`（显式设定上限）或 `policy.model_retries == 0` 时，`rate_limit_extra = 0`，严格按 `limit` 限制；
  - 当 `budget.max_model_attempts == 0`（推导上限）且 `policy.model_retries > 0` 时，`rate_limit_extra = min(max(policy.rate_limit_retries, 1) * budget.max_rounds, 60)`；
  - 只有 `RetryModel` 确认因 `model_rate_limited` 即将执行下一次重试时，才调用 `attempts.allow_rate_limit_retry()` 将本次动态限额 `+1`（累计不超过 `rate_limit_extra`）。
  - 每次真实上游请求仍必然先走 `begin_attempt()` 并发出 `model.attempt`，保证平台的 `require_context_access` 每次重试前都被执行。

### 4.4 可观测事件

- `model.retrying`：`{'turn': turn, 'reason': exc.code, 'attempt': retry_index, 'max_retries': max_retries, 'delay_seconds': round(delay, 2)}`
- `model.routed`：`{'turn': turn, 'from_index': from_index, 'to_index': to_index, 'reason': reason}`

只记录稳定枚举/序号/秒数，绝不包含供应商响应正文、模型 URL 或凭据信息。

## 5. Run 级持久化暂停与延迟续跑（第 3 层）

1. **触发条件（`RunOrchestrator.run`）**：
   - 模型调用抛出 `model_rate_limited` 且 `not output_started`；
   - `getattr(self.store, 'supports_rate_limit_deferral', False)` 为 True（生产 `DurableRuntimeStore`）；
   - `policy.model_retries > 0` 且 `policy.rate_limit_max_deferrals > 0` 且未取消；
   - 当前已延迟次数 `deferrals = int(state.get('rate_limit_deferrals', 0)) < policy.rate_limit_max_deferrals`；
   - 若上游提供了 `retry_after`，要求 `retry_after <= policy.rate_limit_max_defer_seconds`（绝不缩短供应商最小值），否则采用 `min(rate_limit_max_defer_seconds, rate_limit_defer_base_seconds * (2 ** deferrals))`。
2. **状态回退与持久化**：
   - 将本回合尚未产生输出的 `progress.turns` 回退 1，记录 `state['rate_limit_deferrals'] = deferrals + 1`；
   - 持久化 `progress` 并发出 `run.rate_limit_deferred` 事件；
   - 返回 `RuntimeOutcome('queued', error_details={'reason': 'model_rate_limited', 'deferral': ..., 'delay_seconds': ...}, defer_seconds=defer_seconds)`。
3. **平台落盘与续跑（`completion.py` / `store.py` / `session_ledger.py`）**：
   - `ALLOWED_TRANSITIONS[RunStatus.RUNNING]` 允许转入 `RunStatus.QUEUED`；
   - `_finish` 遇到 `outcome.status == 'queued'` 时保持非终态（不写 `ended_at`、不记终态快照、清空 `error_code/error_message/error_details`、写 `run.queued` 事件与审计）；
   - `DurableRuntimeStore.finish` 将 `OutboxRecord` 重置为 `completed_at = None, lease_owner = None, lease_until = None, available_at = now + defer_seconds`，并调用 `session_ledger.requeue_run(db, run_id=run.id, now=now)` 把 `started` 状态的 `SessionAdmissionRecord` 归还为 `queued`（保留原 `seq` 队头位置，跨 Worker/重启安全不产生 `unknown`）；
   - `available_at` 到期后 Worker 重新 claim 执行，加载已持久化的 `progress` 与消息历史无缝续跑；续跑时若 `budget.max_model_attempts == 0`，为剩余回合补足有界 `attempt_limit`。

## 6. 测试与兼容性核对

- 更新 `tests/test_model_terminals.py::test_retry_after_formats_bounds_and_cancellation`：
  - 明确区分“单节点（或全部节点）超长 `Retry-After` 必须被 `recovery_blocked` 阻断”与“主节点超长 `Retry-After` 但备用节点空闲时应立即切流成功”两种场景；
- 保留其余既有测试 100% 通过，并新增专项测试覆盖：
  1. 主模型 429 + 超长 `Retry-After` 立即切到备用模型成功，不阻塞、不误设 `recovery_blocked`；
  2. 所有候选模型都超长 `Retry-After` 时正确 `recovery_blocked` 且不缩短等待时间；
  3. 限流专属退避次数（>2 次 429 后成功）与随机 Jitter 区间；
  4. 单次 `model_timeout_seconds` 与限流退避等待解耦（退避等待时间超过 `model_timeout_seconds` 后，下一次真实请求仍在自己独立超时内成功；同时 Run 级 `max_seconds` 和取消依然能立即打断退避等待）；
  5. 进程级 `CooldownRegistry` 在并发 Run / 子代理 / 压缩模型间共享冷却状态，避免重复打已限流主模型；
  6. `AttemptCounter` 按需限流补偿既防止 429 提前打光预算，又保持有界上限与每次真实请求前触发 `model.attempt`；
  7. `model.retrying` 与 `model.routed` 事件结构与脱敏验证。

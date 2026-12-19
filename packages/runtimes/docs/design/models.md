# 模型网络、失败、用量与限流

PinnedTransport 校验 URL 与每次请求的 origin，在发送前解析 DNS，拒绝任何非全局地址，随后连接经过校验的字面 IP，同时保留 Host 与 TLS SNI/证书域名检查，避免重新 DNS 解析绕过校验。禁止重定向和隐式环境代理。DNS 超时为 5 秒；模型/测试请求还有独立截止时间。部署可在 `configs/nexus.toml` 的 `[model_network].private_host_allowlist` 中显式允许指定主机私有地址与 HTTP，仅在可信私有模型部署时配置。

通过 httpx transport 注入假 HTTP 的既有 Provider 单元测试仍可执行；用户配置的真实请求由 API/worker 装配安全 transport。

## 模型失败、终态和用量

Chat Completions 将已有模型版本的空字符串思考强度视为使用服务商默认行为，请求中省略该字段。

向量适配器使用同一 HTTP 错误分类与拒绝正文上限。认证、请求拒绝、限流和传输失败以稳定错误码交给连接测试、调试及运行时调用方。

`models/errors.py` 使用受限结构化 code/type 和 HTTP 状态分类，不解析自由文本。公开异常只含稳定码；内部 ModelFault 保留 Retry-After、缓冲前是否已输出及禁止恢复标记，兼容 RuntimeFault 消费点而不修改 core。HTTPX 响应 hook 在 SDK 读取拒绝正文前限制为 64 KiB；结构化适配器也有独立读取上限。两种传输均释放响应，SDK 自身重试关闭。

`protocols/state.py` 管理单响应调用身份、参数、块闭合与终态，`structured.py` 只组织 HTTP、可见文本与结果交付。Responses 使用 item_id/回退 output_index 聚合，并以 call_id 关联工具结果；Anthropic 保留初始 input、要求工具块闭合，允许有效 stop reason 后 EOF。Chat 保持严格 finish_reason；DONE 哨兵不足以独立证明完成。结构化显式 failed/error、未知状态、缺终态、坏 JSON 均不得变成正常完成。

`engine/turn.py` 在模型结果收集后拒绝 content_filter，包括同时携带工具的响应；length 工具沿既有编排恢复路径不执行。文本工具包装器在过滤/截断时保留该原因，不从标签恢复调用；上游已经输出但尚在缓冲的失败也会阻止外层重试/切换。调用方通过 aclosing 及时关闭异步流。

`retry.py` 与 `routing.py` 仅恢复 timeout、rate_limited、provider_unavailable，HTTP 暂时集合为 408/429/500/502/503/504。认证、参数、额度、context 和未知显式失败不做传输重试。Retry-After 支持秒和 HTTP 日期；超过已有最大延迟直接禁止本次恢复，不提前重试。模型 timeout/Run 活跃预算包住整个请求与等待，取消可打断等待。部分流失败不会拼接另一个供应商，后续请求才可能使用备用节点。

`usage.py` 接受缺失/null 为未知零值，计数必须是 0..2**53-1 的 JSON 整数，拒绝布尔、字符串、负数、分数和越界。Responses/Chat 缺 total 时用 input+output，Anthropic 用 input+cache_read+cache_creation+output；有效显式 total 包括零值予以保留。累计输出快照覆盖而非累加，Anthropic 输入/缓存计数不会被输出尾块清零。零/缺用量时 Native 仍按既有方式估算预算；不能由计数零推断真实免费调用，也不宣称已观测失败尝试的真实供应商消耗。

模型请求前的输入预估按消息文本、工具参数和工具定义分别统计，使用每三个 UTF-8 字节约一个 token 的保守近似，并加入消息/调用协议开销；UTF-8 字节不再一比一扣 token 预算。收到供应商 usage 后以实际计数更新 Run 预算。零/缺 usage 的降级估值也使用相同文本 token 近似。

## 模型限流弹性、跨 Run 冷却与延迟续跑

模型调用采用三层限流治理，保持 `core -> runtimes -> worker` 单向依赖、不引入模块级可变全局状态：

- **节点冷却与自适应并发（`models/cooldown.py`）**：进程内通过依赖注入共享 `CooldownRegistry`（容量上限 1024）。收到 `model_rate_limited` 时记录单调不缩短的冷却截止时间，并将该路由键的 AIMD 并发上限收敛至 1（串行试探防惊群）；成功响应后清除冷却并按 `1 -> 2 -> 4 -> 解除` 逐步放开。支持可选静态并发上限与最小请求间隔平滑，等待均可取消且不泄漏槽位。
- **切流优先与退避解耦（`models/routing.py`、`models/retry.py`、`engine/turn.py`）**：`RoutedModel` 在未产生输出前遇 429 或其他带 `Retry-After` 的可重试故障时，仅冷却受影响节点并立即切换未冷却、未饱和的备用节点，粘性回归主节点前同样避让冷却中主节点。`RetryModel` 在 `model_retries > 0` 时对 `model_rate_limited` 启用更宽的重试次数/等待上限与对称 Jitter（有供应商 `Retry-After` 时严格不缩短），单次 `model_timeout_seconds` 下沉到每次真实上游请求，不计入退避等待时长（退避仍受 Run `max_seconds` 与取消令牌约束）；发出脱敏的 `model.routed` / `model.retrying` 事件。未显式配置 `max_model_attempts` 时，`AttemptCounter` 为限流重试提供有界按需补偿，每次真实请求仍先执行 `begin_attempt`。
- **Embedding 限流恢复（`models/embedding_retry.py`）**：`RetryEmbedder` 对幂等 Embedding 请求使用相同的重试预算、限流专用退避、`Retry-After` 上限和共享冷却。冷却期内不发送真实请求；成功清除冷却；重试耗尽后保留稳定 `RuntimeFault`。只有知识索引与 GraphRAG 构建使用该包装；交互查询和模型设置页连接测试直接使用底层客户端，以便快速降级或返回结果。
- **Run 级持久化延迟续跑（`engine/orchestrator.py`）**：持久化存储（`supports_rate_limit_deferral = True`）上内存重试耗尽且本回合未产生输出时，若未超 `rate_limit_max_deferrals` 且 `Retry-After` 不超 `rate_limit_max_defer_seconds`，编排器回退本回合计数、持久化进度、发出 `run.rate_limit_deferred` 并返回 `RuntimeOutcome('queued', defer_seconds=...)`；取消信号优先中止，不再延迟。

## 缓存统计与断点

cache_read_reported 区分缺报与显式零，input_tokens_total 表示包含缓存的完整输入。Chat 和 Responses 使用总输入，Anthropic 合计普通输入、读缓存及写缓存。保留既有总量计费逻辑。Anthropic 适配器实验参数 cache_boundary=stable 将最后两个消息断点限制在动态引用之前，跳过和引用合并的消息。默认仍标记工具、系统与最后两条消息。

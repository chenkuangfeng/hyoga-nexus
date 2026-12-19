# Native 执行与恢复

- **回合结果**：`ToolResult(data, next_prompt, disposition)`，disposition ∈ {`continue`、`complete`、`wait_input`、`exit_failed`}。`exit_failed` 必须带原因，不能用空提示推断成功。
- **完成判断**：无工具且内容非空即完成；长度截断可按预算续写；空响应有限次重试（计入预算）；同一内容重复出现判为停滞；工具调用不完整则不执行，交给坏调用恢复。
- **最后一轮**：达到最大步数时禁用工具，仍请求工具则以明确错误结束（参考 Dify）。
- **预算**：逻辑回合、模型尝试、活跃耗时（不含等待用户时间）、token 用量四个维度分别计数，持久累计，恢复后继续累计。累计 token 上限为可选成本护栏，默认关闭（`max_tokens=0`）；回合、模型请求次数、活跃耗时、错误数及单次模型输出/上下文约束继续生效。
- **空间运行配置**：每个空间独立维护七项 Native 默认值；智能体可覆盖回合、累计 Token、回答输出、总时长和压缩触发比例。模型超时和传输重试由空间统一管理，不设置平台层或平台硬上限。Run提交冻结最终配置和空间版本，恢复沿用快照。详见[空间运行配置](../../../platform/docs/design/settings.md)。

- **工具结果视图**：超过 `tool_result_window_rounds` 次模型调用之前的工具结果，在发给模型的视图中替换为单行索引（工具名与首行）；源消息不变。超过 `tool_output_inline_limit` 的输出外置，见 2.5。
- **工具顺序**：同一回合内按模型声明顺序执行，每个调用独立记录 invocation；有副作用的工具之间不并发。工具声明为只读且幂等（`read_only`、`idempotent`，且无副作用、无需审批）时，可在 `parallel_reads` 开启下与相邻只读调用并行；结果仍按模型声明顺序返回。只读声明与副作用冲突时注册即拒绝。
- **取消与等待**：取消信号在模型流、工具和沙箱调用的每个等待点检查；`ask_user` 类工具产生 `wait_input`，释放 worker，回答后在同一 Run 中幂等继续。
- **运行监督（Watchdog）**：执行期间的监控协程按 `[watchdog].interval_seconds` 调用 `DurableRuntimeStore.watch`，只检查 `running` 的 Run：长时间无新事件（`idle`），或最近 `repeat_threshold` 次 `tool.started` 的工具名与参数摘要相同（`repeat`）。命中时追加 `run.watchdog_alert`，同一规则在一次停滞期内只报告一次；Watchdog 不取消、不重试、不修改 Run 状态。检测失败只记日志，不影响 Run。回合数由预算 `max_rounds` 约束，不在 Watchdog 重复实现；"偏离目标"的模型判断不在范围内。
- **执行模型**：每个 Run 新建执行对象（引擎、工具网关、运行上下文），Run 结束即释放；不按会话缓存执行对象。内置工具定义与处理器进程级共享（不含 Run 状态，存储经 `ToolContext.services` 按调用传入）；每 Run fork 注册映射以隔离 MCP 等动态工具，模型 schema 深拷贝。模型客户端每 Run 构建，凭据每 Run 解析并只用于该次调用；进程内按来源共享 HTTP 连接池（不含凭据），地址校验仍逐请求执行；池的上限由 `configs/nexus.toml [model_connection_pool]` 配置（`max_connections`、`max_keepalive_connections`、`keepalive_expiry_seconds`，缺省与 httpx 默认值相同），worker 启动时生效。worker 使用单一事件循环，连接池只在创建它的循环中使用。参考 deer-flow 与 dify-agent。
- **会话状态**：会话状态是版本化的 JSON 快照（v2，只含数据，不含配置、客户端、租约句柄、令牌或模型对象）。Run 结束时（成功、失败、取消均要）在 `finally` 中保存终态快照；未执行的工具调用标记为 `interrupted`，使下一轮历史合法。快照读取失败、版本未知或状态损坏时拒绝该 Run，不静默丢弃历史。
- **恢复**：恢复前校验快照版本、会话/空间/主体、Agent/模型版本、资源授权、审批消费状态与已完成的 invocation，再从挂起点继续。不依赖进程内锁、回调、SDK 句柄或临时资源。进程崩溃后，上一代际未完成的执行转为 `unknown`，会话阻塞，需显式解除（见 2.12）。
- **钩子**：agent/turn/model/tool 的 before/after 类型化钩子，只接收稳定元数据 DTO，不暴露 locals、SDK 对象或凭据；异常隔离，超时忽略。
- **Run 状态**：queued、running、waiting_input、waiting_approval、completed、failed、cancelled、interrupted。同一 Session 同一时刻只执行一个 Run（running、waiting_input、waiting_approval），由派发账本的队首领取与数据库部分唯一索引共同保证。忙时提交的 Run 为 queued，按 FIFO 等待（见 2.12）。

上下文与压缩见[共享上下文](../../../context/README.md)和[请求装配](request.md)。

## 参考实现

GenericAgent `agent_loop.py`（循环形态、StepOutcome、坏调用恢复）；WeKnora `engine.go`（完成判断、守卫）与 `suspend.go`（挂起恢复）；OpenClaw `run-loop.ts`（外层恢复与预算伸缩）；Dify `fc_agent_runner.py`（最后一轮禁用工具）；n8n `executeBatch`（动作产出与执行分离）；Octop `agents/middleware/model_failover.py`（健康感知故障转移）、`agents/settings/runtime_limits.py`（智能体运行参数映射到运行时）、`gateway/steer/`（运行中追加指令）；octop-harness（`compaction.py` 与 `middleware/summarization_limits.py` 压缩时不重发超大历史、`middleware/tool_order.py` 稳定工具顺序以复用提示缓存、`middleware/model_retry.py` 重试策略、`middleware/model_settings.py` 生成参数、`middleware/conversation_mode.py` 回合级工具白名单、`usage.py` 与 `context_usage.py` 用量归一与上下文占用、`protocols/think_splitter.py` 流式拆分思考内容）。取舍：拆为独立组件，不保留单文件循环。

GenericAgent（`agent_loop.py`、`ga.py`、`memory/`）；WeKnora（`engine.go`、`suspend.go`、`compaction/`、`tools/`）；OpenClaw（`run-loop.ts`）；Dify（`fc_agent_runner.py`）；n8n（`executeBatch`）；DeepSeek Harness（`agent-loop`、`spill`）；DeepSeek Super-agent（Watchdog、Chain of Recall、异步工具，设计文章与原型）；Hermes Agent（`memory_tool.py`）；LobeHub（`context-engine`）；RAGFlow（`evidence_registry.go`）；DeerFlow（`agents/memory/`）；Octop（`infra/agents/middleware/model_failover.py` 健康感知故障转移、`agents/settings/runtime_limits.py` 智能体运行参数映射、`agents/settings/tool_catalog.py` 工具目录与禁用策略、`gateway/steer/` 运行中追加指令）；octop-harness（`compaction.py` 与 `middleware/summarization_limits.py` 压缩时不重发超大历史、`middleware/tool_order.py` 稳定工具顺序以复用提示缓存、`middleware/model_retry.py` 重试策略、`middleware/model_settings.py` 生成参数、`middleware/conversation_mode.py` 回合级工具白名单、`usage.py` 与 `context_usage.py` 用量归一与上下文占用、`protocols/think_splitter.py` 流式拆分思考内容）；octop-memory（L0 原始事件 → L1 候选 → L2 原子卡片 → L3 实体页 → L4 审计日志的分层；`pipeline/promotion/checks.py` 候选晋升前的五项检查、`pipeline/recall/` 召回路由、预算、注入前抑制与重排、`domain/retention.py` 按来源的保留规则）。

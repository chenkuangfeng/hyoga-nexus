# 设计：Codex 运行时适配器

## 1. 架构分层与依赖边界

遵循 `core -> runtimes -> platform / mcp -> apps (api / worker / web)` 单向依赖约束：

- `packages/core/src/nexus_core/runtime/`：定义厂商无关的三态能力模型 `CapabilityStatus`（`supported | unsupported | unverified`）与 12 项 `RuntimeCapabilityMatrix`，保留现有 `AgentRuntime`（`capabilities()`、`run(request, context)`）执行端口，不引入任何 Codex 协议类型。
- `packages/runtimes/src/nexus_runtimes/capabilities/`：集中维护 `native`、`codex`（及未实现运行时的占位声明）的能力矩阵计算与资源/工具绑定兼容性判定。
- `packages/runtimes/src/nexus_runtimes/adapters/codex/`：封装完整的 Codex `app-server` JSON-RPC 2.0 适配器，协议结构不出适配器边界：
  - `client.py`：基于 `asyncio.create_subprocess_exec` 的 stdio 双向 JSON-RPC 客户端、白名单环境变量净化、进程组回收、stderr 脱敏缓冲及 `-32001` 指数退避重试。
  - `probe.py`：CLI 版本解析（最低 `0.125.0`）与 `initialize` / `initialized` 能力握手探测。
  - `projector.py`：`item/*` 通知与 `thread/tokenUsage/updated` 到平台 `RunEvent`、`ModelMessage`、`ToolCall` 与规范化 Token 用量的纯函数/有状态投影器。
  - `approvals.py`：`item/commandExecution/requestApproval`、`item/fileChange/requestApproval`（含 v1 `execCommandApproval` / `applyPatchApproval` 兼容）、`item/permissions/requestApproval`、`mcpServer/elicitation/request` 的参数守卫与在线审批决策桥。
  - `adapter.py`：实现 `AgentRuntime` 端口的 `CodexRuntimeAdapter`，编排线程启动/恢复/分支、Turn 驱动、预算与取消中断、消息/调用/轨迹持久化。
- `packages/platform/`：
  - `configuration.py`：读取 `configs/nexus.toml` 的 `[codex]` 部署配置。
  - `agents/service.py`：校验 `runtime_type in ("native", "codex")` 的智能体配置与绑定资源兼容性。
  - `sessions/fork.py` & `sessions/actions.py`：完整分支 Codex 会话时写入 `pending_fork_from_thread_id` 元数据；中间消息截断分支时不继承旧 `thread_id`，改由平台已过滤历史种子启动新线程。
  - `runs/approvals.py` & `runs/store.py`：扩展在线驻留审批（`lease_owner` 存活时不重排 Outbox，直接更新 `ActionApprovalRecord` 并发控制信号唤醒 Worker）。
  - `mcp/run_tokens.py` & `mcp/http.py`：签发和校验 `nxr_` 前缀的 Run 作用域临时 MCP Bearer 令牌，复用 `stateless.py` 只读工具面。
- `apps/worker/src/nexus_worker/`：新增 `codex.py` 装配入口与运行时分发路由（`execute_run` 按 `context.runtime_type` 分发至 `native` 或 `codex`），共用派发账本、心跳监控、Watchdog 与工作区产物收集。
- `apps/web/`：在 `NexusAgentEditorModal.vue` 与 `nexusAgentForm.ts` 中支持读取、选择和保存 `runtime_type`（`native` / `codex`），展示 Codex 运行时下的工具与原生工作区说明。

## 2. 关键技术决策

### 决策 1：直连 `codex app-server --listen stdio://` 异步 JSON-RPC 2.0

- **原因**：`codex app-server` 原生提供完整的双向 JSON-RPC 2.0 协议（可通过 `codex app-server generate-json-schema` 导出权威 v2 Schema）。自己维护约 250 行纯 `asyncio` JSON-RPC 传输层，既能在同一事件循环中非阻塞地并发驱动多个 Run、精确拦截所有服务端审批与提权请求，又能对 `-32001` 过载返回做受控指数退避并计入 `ExecutionBudget`。
- **子进程隔离与回收**：
  - 使用 `start_new_session=True` 创建独立进程组；关闭时依次关闭 `stdin`、向进程组发送 `SIGTERM` 等待退出、超时发送 `SIGKILL`，杜绝 `codex` 派生的 MCP 或命令子进程变成孤儿进程。
  - 环境变量仅保留基础操作系统运行变量（`PATH`、`LANG`、`LC_ALL`、`TERM`、`TMPDIR`、`USER` 等）及显式注入的 `CODEX_HOME`、`RUST_LOG=warn`、单次模型 Key 变量与单次 MCP Bearer 变量，彻底剥离宿主环境的数据库连接串与主加密密钥。

### 决策 2：工作区外的会话级受控 `CODEX_HOME` 与会话映射

- **隔离存储**：当部署未固定全局 `codex_home` 时，平台在受控状态目录 `<workspace_root>/.codex_homes/<tenant_id>/<session_id>/` 下为会话维护 `CODEX_HOME`，而 Codex 的 `cwd` 指向会话工作区 `<workspace_root>/.../sessions/<session_dir>` 并强制 `-c sandbox_mode="workspace-write"`。这样同一会话跨 Run 的 `thread/resume` 可直接命中本地 rollout 文件，同时 Codex 执行的 shell 命令无法越界读写 `CODEX_HOME` 内的配置或认证文件。
- **线程生命周期**：
  1. 无绑定记录：`thread/start`（传 `cwd`、`personality="none"`、`developerInstructions`；若会话已有授权历史消息则格式化为只读历史上下文种子拼入初始指令），成功后写入 `runtime_session_bindings`（`runtime_type="codex"`，`runtime_scope="app_server"`）。
  2. 含 `pending_fork_from_thread_id`：先将源会话的受控 `CODEX_HOME/sessions` rollout 硬链接/复制到新会话 `CODEX_HOME`，再调用 `thread/fork(threadId=source_thread_id, ...)`，返回新 `thread_id` 后持久化并清除待分支标记；若失败则回退到带平台授权历史种子的 `thread/start`。
  3. 常规续聊：`thread/resume(threadId=stored_id, ...)`；若 rollout 丢失或返回 ID 不匹配，记录 `runtime.thread_restarted` 事件并回退为带历史种子的 `thread/start`。

### 决策 3：在线驻留审批桥与单次 `accept` 策略

- **在线挂起与唤醒**：Codex 的 `requestApproval` 必须在同一 stdio 连接上收到 JSON-RPC response 才能继续当前 Turn。因此适配器收到需人工确认的审批请求时：
  1. 调用 `store.begin_inline_approval` 在一个短事务内写入 `ActionApprovalRecord(status="pending")`、发出 `approval.requested` 事件，并将 `RunRecord.status` 置为 `waiting_approval`（**保留 `run.lease_owner` 与 `OutboxRecord.lease_owner`**）；心跳协程对同一 `worker_id` 持有的 `running` 与 `waiting_approval` 状态均允许续租。
  2. 等待期间暂停活跃耗时累计（不扣减 `ExecutionBudget.max_seconds`），协程等待事件总线控制信号 `wait_for_signal_async` 或轮询数据库审批状态 / 取消令牌。
  3. 用户调用现有审批 API `POST .../approvals/{id}` 时，`approvals.resolve()` 检测到 `run.lease_owner is not None`：更新 `ActionApprovalRecord`（若 `remember="session"` 则校验并创建 `ActionGrantRecord`）、将 `run.status` 切回 `running`、追加 `approval.resolved` 事件，并通过 `channels().control.notify(run.id)` 立即唤醒 Worker，**不重排 Outbox**。
  4. Worker 唤醒后原子消费该 `ActionApprovalRecord(status="consumed")`，向 Codex 回复结果。若等待期间用户取消了 Run，则自动向 Codex 回复 `"cancel"` 并发送 `turn/interrupt`。
- **撤权即时生效保证**：即使平台用户选择了「本会话允许」，适配器向 Codex 永远只发送 `"accept"`（绝不发 `"acceptForSession"`）。后续同类调用 Codex 仍会发起 `requestApproval`，由适配器实时查询数据库的 `ActionGrantRecord`（`store.grant`）自动回复 `"accept"` 并写审计。用户在界面撤销会话授权后，下一次调用立即恢复人工审批。
- **参数守卫与提权拦截**：
  - `commandExecution` 命令文本先经 `nexus_tools` 参数守卫扫描：命中 `CRITICAL` 直接 `"decline"` 并发出 `tool.guard_finding`；命中 `HIGH` 强制 `reason="guard"`（不可记住会话）；智能体 `tool_access == "read_only"` 时直接 `"decline"`。
  - `item/permissions/requestApproval` 一律回复空权限 `{"permissions": {}}`，拒绝任何超出工作区的额外读写或网络提权。

### 决策 4：零迁移 Run 作用域平台 MCP 工具桥

- **机制**：当智能体绑定了平台只读工具（知识库检索、记忆读取、网页检索、历史会话搜索、技能读取等）且 `[codex].mcp_base_url` 已配置时：
  1. Worker 在 Run 启动准备阶段生成高熵随机令牌 `nxr_<urlsafe_token>`，仅将 `sha256(token)`、允许的只读工具白名单 `allowlist` 与已授权知识库 `kb_ids` 写入当前 Run 的 `NativeRunStateRecord.progress["mcp_bridge"]`。
  2. 通过 `-c mcp_servers.nexus_platform.url="<mcp_base_url>/mcp/<run_id>"` 与 `-c mcp_servers.nexus_platform.bearer_token_env_var="NEXUS_MCP_BEARER_TOKEN"` 加上子进程环境变量传给 `codex app-server`。
  3. API 进程的 `_EndpointAuthMiddleware`（`/mcp/{id}`）扩展支持 `nxr_` 令牌：校验 `id == run.id`、`run.status in ("running", "waiting_approval")`、用户成员身份有效且哈希常量时间匹配后，构造 `EndpointScope(tenant_id=run.tenant_id, owner_id=run.principal_id, kb_ids=..., allowlist=...)` 交给既有 `stateless.py` 执行。
  4. Run 结束时在 `finally` 中清除 `mcp_bridge` 且 `run.status` 变为终态，令牌自动永久失效。无需新增数据库表，同时兼容 `split` 双进程与 `embedded` 单进程部署。

### 决策 5：事件、消息与轨迹双写兼容

- **工具调用 ID 对齐**：对 `commandExecution`、`fileChange`、`mcpToolCall`（平台内置 MCP 服务自动去前缀还原为平台工具名，如 `search_knowledge`）、`dynamicToolCall`、`webSearch` 生成确定性 `call_id`。`item/started` 写 `ToolInvocationRecord` 与 `tool.started`；`item/completed` 调 `finish_tool` 并向 `messages` 表追加成对的 `assistant(tool_calls)` + `tool(tool_call_id)` 消息。
- **Token 用量归一化**：`thread/tokenUsage/updated` 中 `last.inputTokens` 已含 `cachedInputTokens`，按 Responses 语义归一化记录 `input_tokens`、`cached_tokens`、`output_tokens`、`reasoning_tokens`、`total_tokens`，不双计缓存输入。
- **轨迹快照**：每个 Codex Turn 写一条 `RunTrajectoryRecord`，保存脱敏的 Turn 输入摘要、生效模型/沙箱参数、工具/消息响应摘要及归一化 `usage`，使工作台「轨迹」标签页统计卡片与步骤检查器完全可用。

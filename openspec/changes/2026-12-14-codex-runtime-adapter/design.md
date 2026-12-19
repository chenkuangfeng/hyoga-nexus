# 设计：Codex 运行时适配器

> **待确认的 4.5g**。新协议以本文末尾 4.5g 和对应规格为准。此前的只读工具列表、关闭原生发现、动态创作与脚本回调描述仅适用于旧协议和在途运行。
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

- **隔离存储**：目标设计中，即使配置了认证来源，平台在受控状态目录 `<workspace_root>/.codex_homes/<tenant_id>/<session_id>/` 下为会话维护 `CODEX_HOME`，而 Codex 的 `cwd` 指向会话工作区 `<workspace_root>/.../sessions/<session_dir>` 并依据有效权限选择只读或受限写入沙箱。会话状态的读取边界需要独立验证。
- **线程生命周期**：
  1. 无绑定记录：`thread/start`（传 `cwd`、`personality="none"`、`developerInstructions`；若会话已有授权历史消息则格式化为只读历史上下文种子拼入初始指令），成功后写入 `runtime_session_bindings`（`runtime_type="codex"`，`runtime_scope="app_server"`）。
  2. 含 `pending_fork_from_thread_id`：先将源会话已授权的目标线程快照独立复制到新会话 `CODEX_HOME`，再调用 `thread/fork(threadId=source_thread_id, ...)`，返回新 `thread_id` 后持久化并清除待分支标记；仅确认源线程失效时回退到带平台授权历史种子的 `thread/start`。
  3. 通过 4.12 同步和授权检查后的常规续聊：`thread/resume(threadId=stored_id, ...)`；返回 ID 不匹配则保留绑定并报错，仅确认 rollout 丢失时，记录 `runtime.thread_restarted` 事件并回退为带历史种子的 `thread/start`。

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

## 后续优化设计

### 交付顺序与职责

4.7 建立基线后，4.8、4.9、4.10 可独立开发。三项联合验收后，先完成 4.12 的 C1–C5，再完成 4.11 事件通道和 4.12 的 C6–C9，4.13 和 4.14 可并行。4.15 依赖前述生命周期、授权和观测机制。4.16 随各阶段渐进拆分，4.17 统一验收。真实账号缺失时可继续夹具和离线工作，在线项保留未验收状态。

- 平台持有授权、租约、事务、消息、用量与审计。Worker 解析有效策略并管理进程。适配器处理协议和事件。跨包 DTO 仅携带稳定字段，Web 使用能力矩阵决定入口。
- 改动前核对 Hermes 传输层、Octop 与 octop-harness 的委派、权限和取消实现，对照目标 CLI 生成的 Schema、源码与真实通知。记录版本、差异和兼容策略，不根据版本号直接开放细粒度能力。

### 权限、恢复与用量

- 取部署、智能体、自动化任务和当前授权的交集。只读时移除额外写根，验证启动、恢复和分支三条路径。能力无法保证时拒绝执行。对认证来源与会话目录分别校验，旧共享目录按绑定清单迁移，先预演、备份、校验归属再切换。无法证明归属的数据保留隔离，禁止整目录复制。
- 读取绑定和版本，在同一总截止时间内对明确可重试的准备请求退避。重建成功后在平台事务内复核租约与旧绑定，条件更新并记录事件。竞争失败方停止启动 Turn，孤立线程登记待清理。区分协议重试次数和模型调用预算，结果未知的 turn/start 不重发。
- 用固定样例校准 last、total、缓存、推理与压缩重置语义。若累计值可信，以同一线程同一计量周期的基线差值累计，持久化检查点和事件去重依据。示例为基线 1000，累计通知 1100、1100、1350，本 Run 增量 350。缺基线、乱序或计数回退且无法重建时标记不完整，禁止按零结算，强制配额场景暂停后续执行。区分上下文占用、Run 消耗和按模型价格版本估算的费用。超限后请求中断并记录实际超额，流式通知无法保证调用前硬限额。

### 事件、上下文与交互

- RPC 响应直接分派，审批与取消预留容量，数据按字节和条数限流。只合并同一 Turn、Item、类型的连续增量，按序号在工具边界和终态前刷新。慢消费者持续超限时明确中断并记录原因。可回放事件保持先落库再发布，临时增量沿用实时通道。
- 正常续聊沿用原线程。重建时重新授权，按模型窗口预留输出，优先保留当前请求、任务状态、近期成对工具消息，再纳入摘要和产物引用。历史与指令分离，无法表达原角色时仅使用受限数据摘要并显式提示缺失。压缩事件按能力映射，缺少数据时显示未知。
- 追问使用 running → waiting_input → running，记录问题 ID、过期时间和处理结果。等待期间维持租约、暂停活跃计时并限制工具访问。追加指令仅接受当前运行中的 Turn，按 Run、Turn、请求 ID 去重。API 复核主体和当前状态，已结束请求返回冲突。Worker 丢失时收敛为中断，禁止自动重放。前端区分已提交、已接收和失败。
- 文件清单以授权工作区执行前后快照为准，工具事件补充来源。记录相对路径、类型和前后摘要，限制容量、保留期与下载权限。排除凭据和越界链接。撤销需用户确认、独占工作区、复核写权限与当前摘要，整轮先预检所有目标，再用恢复日志保障部分失败可恢复。二进制或超限文件明确标记可恢复范围。

### 进程复用与发布

仅在同一租户、主体、Session、Worker 租约及配置版本一致时尝试复用。当前 MCP 地址、令牌与模型凭据在启动时注入，无法证明逐 Run 刷新和清除旧状态时强制冷启动。禁止为命中缓存延长令牌寿命。单 Session 串行，租约丢失、撤权、凭据过期或进程异常时立即回收。初始实验参数为空闲 300 秒、每 Worker 4 个进程，按 RSS 调整。

在相同硬件、CLI、模型和输入下对比冷暖各至少 30 次，分开统计进程准备、首个文本增量和总耗时的 p50/p95。建议启用条件为准备时间 p95 降低至少 20%，首字 p95 回退不超过 5%，峰值资源未越部署预算，隔离与回收检查全部通过。数值为实验目标，4.7 后复核。未达标时保留按 Run 启动。

按测试空间、小范围租户、全量逐步开放。交互、撤销、复用独立关闭，先停止新请求再排空在途任务。涉及隔离或计量异常时暂停受影响的 Codex 路由并保留审计，禁止回退到共享目录或放宽权限。持久化变更采用兼容新增、回填校验、切换读取的顺序，保留旧记录至验证完成。

### 4.12 统一上下文引擎（目标设计）

#### 包边界与数据流

1. Core 保留 ContextBlock、ContextProvider、RunContextSnapshot、AssemblyManifest 与压缩契约。RunContext 继续仅承载取消与进度。通过向 RunRequest 增加可选快照兼容旧调用，提供快照时 messages 必须与快照投影一致，禁止二次拼接。
2. Platform 继续负责 runs/preparation.py 的来源收集、授权、配置摘要与会话水位复核，持有消息、摘要链、依赖清单和绑定事务。插件、技能、记忆、知识证据和文件引用仅按原授权及触发条件进入。Worker 注入提供者与持久化端口。
3. nexus_context 仅依赖本地 core，负责排序、去重、位置、历史分组、预算分配、摘要规划及清单生成。无 ORM、厂商 SDK 或跨 Run 可变缓存。保留平台已有装配入口并委托共享实现，避免重复运行提供者。
4. Native 保留逐步工作视图、模型请求编码、精确计量反馈和执行循环。Codex 负责 Thread 同步、协议转换和原生窗口压缩。平台摘要服务于跨 Run 续接，外部压缩通知只用于观测，禁止据此推进平台摘要切点。

#### 预算、压缩与迁移

模型窗口与 Agent 上限取有效较小值，先扣输出预留、安全余量、冻结指令和工具定义。剩余预算按任务动态分配，保护当前输入、未完成约束、工具交换和证据句柄。按现有策略精简工具结果、选择完整交换、生成增量摘要、必要时合并摘要。无法容纳受保护内容时明确返回预算错误。保留 through_sequence、替代链、旧检查点兼容、持久冷却、CAS 探测和降级恢复。窗口占用独立于累计 Run 消耗。

分步迁移纯函数、规划器和压缩协调后切换 Native。对固定输入并行比较新旧计划，外部调用复用录制结果，只让主路径写库和触发模型。差异未解释前保留旧路径。回退时关闭新规划与跨 Runtime 切换，继续读取兼容检查点，保留审计与绑定记录。

#### 跨 Runtime 同步

每个会话按 Runtime 独立记录绑定、已确认消息序号、上下文依赖指纹和版本。AssemblyManifest.source_watermark 表示规划读取位置，不代表外部线程已接收。切换时复核目标智能体权限、模型能力和资源绑定。旧记录没有可信位置时按未同步处理。

- 同源且权限有效时复用。若已同步 85、平台历史截至 120，仅考虑获授权的 86–120，当前输入单独提交一次。协议不能保留角色或缺少可靠确认时，使用授权快照重建。历史不得进入开发者指令。
- 历史截断、撤权、指纹不匹配时禁止继续携带旧内容的线程或进程，先使旧绑定不可复用，再按授权重算或拒绝。仅配置变化也重新评估，不能只比较序号。分支使用自己的历史上界。
- 确认接收后在同一平台事务内校验租约、绑定版本与来源版本，持久化水位及审计。超时或确认后落库失败时标记状态不确定，隔离旧线程，禁止盲目重放。临时恢复故障仍适用 4.10 的保留策略。

### 4.7 Linux 协议基线

参考 Hermes `eb1b4c5b61` 的 initialize/initialized 顺序与断流测试，沿用双向 stdio。Octop `4811eb4` 的 ACP 设置负责命令配置，octop-harness `db8f47b` 的服务独立校验协议、处理权限取消与超时。Nexus 继续分开检查 CLI 版本、握手和实际 Turn。下面两版生成的 Schema 均声明 steer、用户追问和压缩通知，尚未验证实际交互。最低声明版本 0.125.0 仅测模拟握手，Windows 和真实账号待测。

使用 tests/test_codex_cli.py，真实 CLI 配合本地合成 Responses，首次返回未注册工具，再返回 128 个片段共 65536 字符。两轮使用独立进程和同一临时目录。除探测外，各时间均为从启动前算起的累计毫秒。队列为消费时采样最大条数，RSS 仅统计直接子进程。每项一轮，机器负载未控制，不用于版本性能排名。

| CLI | 操作 | 探测 | 启动 | 握手 | 线程就绪 | 首字 | 完成 | 队列 | RSS KiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.167.2 | 新建 | 111 | 2 | 405 | 475 | 805 | 981 | 37 | 142216 |
| 0.167.2 | 恢复 | — | 12 | 305 | 515 | 666 | 938 | 65 | 149884 |
| 0.178.0 | 新建 | 186 | 20 | 1099 | 1595 | 3391 | 3576 | 116 | 136228 |
| 0.178.0 | 恢复 | — | 35 | 841 | 1248 | 1677 | 2042 | 45 | 141164 |

两版均观测到 (last.totalTokens, total.totalTokens) 首轮 (55,55) → (105,160)，恢复后 (105,160) → (105,265)。4.9 的预期 Run 增量分别为 160 与 105。当前仅保留 last 的逻辑会少计首轮 55，恢复时也不能将旧值重复计入。临时目录下 CLI 提示无法创建辅助命令，未验证真实 shell 执行。

### C1 离线迁移基线

GenericAgent `a9a36b4` 的 agent_loop.py 在回合结束后将新输入与工具结果交给会话。WeKnora `e1f9a6166` 的 compaction/cutpoint.go 保护系统前缀和工具结果边界。OpenClaw `7293e892` 的 run-loop.ts 单独处理压缩后重复触发保护。Nexus 继续使用平台授权消息和摘要链作为来源，由共享包规划完整交换、估算预算、执行摘要交接，保留 Native 的回合循环与压缩后恢复控制。

在迁移前修复评估脚本的模型与智能体创建接口。assembly_benchmark.py 使用脚本模型完成 20/20 案例，45 次准备、426339 个输入字符、2398 条准备 SQL，两个请求前缀摘要。准备时间 p50 62.96 ms、p95 138.37 ms。prompt_prefix_benchmark.py 的 20 组尾部布局均保留来源并改善共享前缀。compaction_quality.py 的 4 组结构化结果包含小预算拒绝检查。迁移后要求案例完成数、输入字符、前缀摘要、工具批量授权次数、结构化交接结果和保留用户消息数一致，SQL 不增加。耗时只作诊断，单轮离线测试不能衡量模型质量与缓存命中率。

### C2–C5 迁移核对

迁移后 20/20 脚本案例完成，45 次准备，输入字符、前缀摘要、准备 SQL 总数、批量授权次数和保留用户行数一致。前缀与压缩结构 JSON 逐字节相同。准备耗时 p50 66.57 ms、p95 148.80 ms，测试与其他进程并行，尚不能判定延迟趋势。共享包离线构建通过，280 项上下文、压缩、Runtime 契约及 Codex 专项通过。

装配修复涵盖外部记忆事务外收集后的版本复核。完整本地索引按需读取，使用快照创建时间检测刷新，复用时校验提供者代次并仅取经过围栏处理的外部贡献。回归夹具使用实际常驻的偏好类记忆。摘要链测试在对应迁移版本验证回退，再升级至 head，避免跨越后续不可逆迁移。

#### 会话切换与确认位置

同一智能体沿用既有编辑入口切换 Runtime，作用于后续提交。排队时冻结的 Runtime 与执行时不一致会拒绝执行。准备阶段排除其他排队请求，进入运行态时更新会话 Runtime。Codex 在发送前把绑定置为待确认，只有正常完成、租约有效、绑定版本未变且来源授权复核通过时，才与终态一起提交已确认序号和授权来源、配置指纹。完整分支同时检查父线程是否仍停在分支点。历史存在缺口、旧绑定无确认或接收不确定时通过平台快照重建。确认位置只用于一致性核对，不能推断外部模型实际保留了多少文本。

#### 4.10 连续恢复与上下文观测

Linux CLI 0.167.2 和 0.178.0 分别在本地 Responses 模拟服务完成一次新建及 19 次独立进程恢复，逐轮核对同一线程 ID、只读策略、65536 字符输出与计量。首轮 160，后续每轮 105，第 20 轮累计 2155。两个版本各通过 Schema 和本地对话测试，均跳过在线模型。该结果不覆盖真实账号、Windows、审批重启或线上限流。

工作台按 Run 读取上下文块数、线程重建和确认事件。原生压缩仅消费协议 contextCompaction 项，使用已有压缩事件与轨迹，不填充未知的压缩收益。Codex 最近请求输入量按 last.inputTokens 记录，未上报时显式传空，禁止用累计计费或续聊增量计算窗口占用。

#### 4.8 只读与登录隔离验收

Linux 0.167.2 和 0.178.0 均以只读线程、禁止审批、本地 Responses 和 gpt-5.4 工具能力配置执行真实 exec_command。命令在 pytest 临时目录打印启动标识，并分别尝试在工作区和相邻 outputs 写入同名文件。两次写入均报错，两个文件均不存在，过程中无审批请求。只读自动化覆盖命令和补丁反向审批。双租户三会话并发验证使用合成登录文件，不代表真实账号刷新可用。

#### C8 轨迹来源

轨迹读取在一次事务内检查 Run 可见性和来源授权。当前仍获授权的执行主体可以查看 Run 级来源分类计数，分类仅使用平台固定词表。非执行主体查看包含私有来源依赖的记录或来源失效时，保留状态、时间与计量，清空请求及响应快照和来源计数。旧接口和旧记录缺少分类时不根据历史事件中的名称猜测。重新读取失败时清除已缓存的对应轨迹。

轨迹来源事件在持久化分页及实时 SSE 返回前按查看者重新授权。工作台保留原生推理标记，防止缺少答复时将推理误作最终答复。SQLite 上的轨迹、进度、事件和完成事务复用现有的写入预占与租约校验，避免并发轮询触发读事务升级冲突。PostgreSQL 保留原有行锁顺序。

#### C9 迁移与回退验收

再测 20/20 个脚本案例、45 次准备、426339 个输入字符、2398 条准备 SQL。剔除耗时后装配 JSON 与 C1 基线完全一致，前缀和压缩质量 JSON 逐字节相同。准备耗时 p50 59.83 ms、p95 121.33 ms，单次结果不作为速度提升承诺。

使用 evals/context-performance/rollback.py 在同一临时 SQLite 库中依次运行当前 Native、411f4ef4 的 Native 和当前 Native，两个租户各执行三轮。原始消息保留且摘要正常接续，未混入另一租户标记。上下文账本、压缩检查点与轨迹迁移专项通过。该演练仅更换 Runtime 源码，保留当前平台和 Core，不覆盖生产数据库或真实模型。真实 CLI 的 20 轮记录见 4.10。Web 使用受影响组件类型检查、单元测试和 Chromium 轨迹回归，全量类型检查因资源限制仍待 4.17 复核。

### 4.13 交互协议验证与投递边界

在 Linux 上以本地 Responses 回环分别验证 Codex CLI 0.167.2 和 0.178.0。两版均要求 turn/steer 携带 expectedTurnId，活动 Turn 返回相同 turnId，错误 ID 和结束后的请求被拒绝。追问在 Default 模式默认不可用，仅在探针显式开启实验项 features.default_mode_request_user_input 后收到 item/tool/requestUserInput。两条路径都检查下一次模型请求包含答复。生产追问保持关闭，直到同进程等待、取消和恢复行为通过验证。

补充指令仅在已验证的适配器声明当前 Turn 可接收时排队。沿用 Run 所属主体和幂等键校验。投递前在租约内记录尝试，匹配 ACK 后才写入用户消息与 input.injected。未确认的投递不自动重放，结束时关闭入口并对剩余指令记录失败。事件只携带指令 ID 和固定原因码。

### 4.5a 启动前检查与协议断开

Linux 真实 CLI 0.167.2 和 0.178.0 在读取自定义供应商 wire_api="chat" 时退出 1，尚未回复 initialize。平台模型编辑器默认 Chat Completions。对 model_profile 和实际选择模型凭据的 auto，自定义地址仅使用 Responses，显式不兼容的配置在读取密钥和签发 MCP 令牌前失败，提示另建 Responses 模型或使用 Native。保持未指定协议的旧配置和 CLI 内置供应商路径，避免将只支持其他协议的自定义端点静默改写。文件登录路径不使用模型配置的协议。

参考 Hermes 在管道关闭后等待 stderr 读取结束的做法，按异步 Worker 约束限时收集自然退出码和固定诊断分类。分开记录初始化、线程准备、Turn 提交和回合执行。只有固定枚举与退出码可出现在日志、Run 和事件中，禁止输出命令、原始 stderr、配置值与用户内容，清理主动终止的退出码不可作为中断原因。保留 interrupted 终态且不重放副作用。

本机自检运行于 Worker 身份，复用版本探测、命令解析与参数生成，在临时目录、假密钥和回环地址下握手。可按 Run ID 只读查询其模型当前协议和是否已发出 model.started，区分历史记录与当前配置。不使用真实模型、登录文件、工具或 MCP 令牌，不创建 Run。

自定义端点在 CLI 启动配置和线程请求中同时指定 nexus_provider，API Key 只注入该供应商的环境变量。Linux 上的 0.167.2 仅在线程请求指定时曾在本地合成环境返回认证错误。启动时指定后，0.167.2 和 0.178.0 均完成 Worker 到本地 /v1/responses 的鉴权与整轮执行。Windows npm 的嵌套和提升目录使用路径解析夹具验证，Windows 实机执行仍待确认。

### 4.5b 每次运行独立的 Responses 转换
Worker 为非 Responses 模型建立仅监听 IPv4 回环的临时服务，用每次运行随机令牌鉴权。真实密钥只交给 Native 模型适配器，地址、模型、输出上限由 Worker 固定。转换消息、函数和自定义工具、推理摘要、SSE 和累计用量。工具仍由 CLI 与原审批链执行。断开取消上游请求，结束销毁监听与模型。仅支持完整文本历史，拒绝未实现的多模态和增量状态。

### 4.5c Codex 轨迹完整快照
启用 `ModelBridge` 时由转换桥按每次真实 `/v1/responses` 请求直接写入 `RunTrajectoryRecord`（包含转换后的完整消息链、函数与自定义工具定义、完整返回文本、工具调用及单次/累计用量），`CodexRuntimeAdapter` 不再重复写入 Turn 级汇总记录（仅在尚未到达转换桥即失败时补写失败记录），避免统计面板重复累计输入与缓存 Token。Responses 直连或文件登录模式保留 Turn 级 `RunTrajectoryRecord`，但完整保存 `developerInstructions`、历史种子、参考数据块、宿主/MCP 工具定义以及完整回复 `text` 与 `tool_calls`，受统一的 `read_trajectory` 来源权限复核保护。

### 4.5d 绑定兼容性
技能目录补充当前版本未获支持的 Codex 能力标识，复用发布校验的能力矩阵。编辑器结合本地执行、工具白名单和 Codex 接管的依赖判断兼容性，单项、键盘、批量、版本更新与自动补齐共用限制。切换运行时保留旧选择，用户明确移除冲突后方可提交。目录中的新版本不得替代旧绑定参与删除，历史版本仍由服务端复核。

<a id="codex-skill-plan"></a>
### 4.5e 统一技能服务和 Codex 指令管理

**决策**：平台管理技能身份、版本、授权、草稿与保存。Codex 决定何时读取技能，使用获准的工具完成任务。先修复技能读取，再隔离自动发现的技能与指令，最后按租户灰度开放创作。写入默认关闭。

#### 1. 修复技能读取与版本选择

- 原 Worker 将本轮有效的平台工具与只读白名单取交集，配置 `nexus_platform` MCP 服务。令牌核验会恢复租户、用户、工具和知识库范围，但 `mcp/stateless.py` 的三个技能分支使用全零智能体 ID。目录由真实智能体装配，正文、资源和搜索却无法找到对应绑定或该智能体下的个人技能。
- 为 Run 临时令牌单独构造调用上下文。API 从已核验的运行记录与会话关系解析智能体和授权版本，拒绝模型自行指定主体、版本或放宽范围。每次调用复核运行状态、租约、资源撤权与工具绑定，无法确定版本时拒绝并要求重新装配。长期端点不借用 Run 身份，不扩大现有权限。
- 对齐 Native 的技能服务、可见性和来源记录。搜索、正文和资源文件共用同一版本选择规则，先查已授权绑定，再查本用户在该智能体下的个人技能。目录仅传名称、说明与必要依赖。按需读取 `SKILL.md` 和附件，记录实际版本与来源，禁止越界路径和跨主体读取。
- 绑定技能所需的 `load_skill`、`read_skill_file` 仍需授权，`search_skills` 单独控制。技能声明不会授予工具权限。Codex 可用命令能力也不等于已实现平台 `run_skill` 的依赖安装、沙箱、超时和审计语义。

#### 2. 区分工具来源与技能创建入口

| 入口 | 所有者及结果 | 建议策略 |
| --- | --- | --- |
| 平台 `manage_skill` | 当前用户、当前智能体下的草稿 | 仅授权创作时提供，按动作校验 |
| 平台 `save_skill`、`rollback_skill` | 平台个人技能的版本变更 | 每次确认，记录操作者、目标版本和结果 |
| Codex `$skill-creator` | 指导模型生成技能目录与文件的内置技能 | 企业托管默认不提供，开发模式可按策略启用 |
| Codex `$skill-installer` 和自动发现目录 | 影响本机可发现的技能 | 默认不引入宿主用户目录，安装和导入走单独授权 |

两条创作路径没有直接的函数名冲突，但同一句“创建技能”可能落到不同存储。平台场景只提示平台入口。确需导入文件时由用户选择，校验路径、名称、附件、扫描结果和基线版本，仅生成草稿。同名不同来源不合并、不自动覆盖。企业共享仍需显式提交审核。

**写操作通道**：使用 app-server 的动态工具声明及反向调用，由持有租约的 Worker 调用平台公共工具执行服务，复用 Native 的参数校验、草稿、审批、扫描、版本检查和审计。外部输入仅传操作参数，不暴露宿主绝对路径。为 Codex 提供符合实际能力的工具说明，不能承诺其终端可直接访问 Native 的 `/drafts`。如目标 CLI 不支持可靠回调，保持写能力关闭，平台界面仍可编辑草稿。不要向 `READ_ONLY_TOOL_NAMES` 添加写工具。

审批绑定用户、智能体、操作、草稿内容摘要和基线版本，内容变化须重新确认。用运行、调用标识和审批记录关联持久化结果，重复回调返回原结果，超时未知先查状态。取消、租约丢失、撤权、只读任务和无人确认时禁止提交。CLI 自带的工具确认不能替代平台保存审批。

#### 3. 提示词和自动发现隔离

| 指令模式 | 请求行为 | 适用范围 |
| --- | --- | --- |
| 保留默认 | 不传 `baseInstructions` | 存量智能体和回退 |
| 平台精简 | 仅在启用 save_skill 时传保存确认提示，保留 `developerInstructions` | 通过验收的新业务智能体 |
| 空基础指令 | 显式传空字符串 | 仅诊断和对照测试 |

不把租户数据、凭据或工具授权写入基础指令。保留模型需要的协议、运行约束和工具定义。平台角色、用户输入、检索资料分层传递，权限在服务端强制执行。

**本地证据**：CLI 0.167.2，隔离的新线程，真实 Worker 和 Chat Completions 回环桥，模拟供应商。临时在测试进程改写 `thread/start`，检查 CLI 到桥的两次请求。省略字段时首条开发者消息的内容结构字符串长度为 17251，传短标记后为 50，传空串后该消息消失。三组都保留另一条含技能目录的开发者消息。该长度包含结构字符，不是 Token 数。只看顶层 `instructions` 会漏掉差异。不外推到旧线程、分支、其他版本或真实模型效果。平台按部署配置在新建、恢复、分支三个路径传递基础指令。官方另有 [model_instructions_file](https://developers.openai.com/codex/config-reference/) 配置，平台优先按线程传参，避免修改全局配置。

分别检查用户目录、项目祖先目录、管理目录、系统技能和 AGENTS.md。为 Worker 提供受控 HOME、目录挂载和技能来源策略，结合 CLI 的技能列表及实际模型请求验证。若无法保证隔离，严格托管模式拒绝启动。只移除目录提示无法限制文件访问。指令模板、运行时版本或技能策略变化时重新评估线程复用，必要时从已授权历史重建。参考 [Codex 技能发现与同名规则](https://developers.openai.com/codex/skills/)。

#### 4. 认证来源和状态目录

独立运行 Codex 时，环境变量 `CODEX_HOME` 指定本地状态目录，缺省为 `~/.codex`，详见[官方配置说明](https://developers.openai.com/codex/config-advanced/)。Nexus 的 `[codex].codex_home` 是文件登录来源。Worker 始终为实际会话指定 `<workspace_root>/.codex_homes/<tenant_id>/<session_id>`，与可写工作区分开。子进程的 HOME 与 USERPROFILE 均指向会话状态目录下的 user。

| auth_mode | 未设置 codex_home | 设置 codex_home |
| --- | --- | --- |
| model_profile（推荐） | 使用平台模型凭据，缺失则失败 | 仍用平台凭据，不借用登录文件 |
| codex_home | 无法使用文件登录 | 从受控目录临时复制普通文件 auth.json |
| auto | 有模型凭据则用，否则失败 | 有凭据优先使用，缺少时才用文件登录 |

不复制源目录的配置、插件或历史，不回写刷新结果。运行结束清理临时登录文件，异常残留按运维流程处理。不要用多个租户共用的个人登录目录实现技能共享。

#### 5. 配置展示、验收与回退

- 工具目录仅返回 Native 用户工具偏好。Codex 新建时不预选平台工具，两个运行时均不预选技能。旧 TOML 中的预选项忽略。存量显式绑定保持原样。编辑器区分平台绑定、运行时声明、实际转发和已验证可执行状态，标明来源、不可用原因及接管关系。同名搜索工具只启用一条授权路径。未知能力不按可用处理，不写死 CLI 工具数量。
- 以 `weekly-report` 验证双运行时读取同一版本与仅已授权的记忆工具，以 `demo-ping` 验证附件读取。覆盖双租户、同用户不同智能体、私人同名、撤权、会话恢复、分支和长期端点隔离。写入用例须覆盖拒绝、重复回调、审批期间编辑、断线恢复、扫描失败及回滚。
- 对新建、恢复、分支分别比较默认和精简请求的实际输入 Token、工具命中率、任务完成率及越权尝试。分别验证直连和两种转换协议。出现越权或重复写入即停用相关能力。回退时停止新写入、核对在途操作、保留草稿和审计、恢复默认基础指令并重建受影响线程。


#### 6. 交付边界

严格模式限 Linux 正式版 0.167.2、0.178.0，通过版本、技能目录、动态工具声明和反向调用分步验证。正向校验线程、回合、工具和调用标识。平台按 Run 持久化调用摘要和最小回执，草稿与回执同事务提交。重复回调在同进程返回缓存结果，恢复时可识别已提交的写操作。跨 Run 新请求仍须审批。导入使用显式选择的正文和文本附件，经 `manage_skill.create` 创建草稿，禁止自动扫描登录目录。脚本执行和企业发布保持各自既有流程。

Linux 真实 CLI 测试使用本地模拟供应商。Responses 覆盖三种模式的启动、恢复和分支，Chat Completions 与 Anthropic Messages 覆盖三种模式的新建请求。实际供应商质量、成本和转换协议多轮效果仍需部署方在放量前评估。

#### 7. 精简首轮请求

沿用 Hermes 的启动参数与协议分层，由 Worker 直接配置 CLI 的权限说明和环境上下文开关，避免在转换桥按字符串删除用户数据。minimal 仅在有创作工具时强调确认保存，empty 无基础指令。两个模式仅在首轮精确匹配简单问候时按来源键省略技能目录、知识库目录与常驻记忆，保留其他贡献、原始消息和角色。默认模式、真实权限和审批不变。

### 4.5f 平台技能脚本
复用 Native 的平台版本解析、脚本校验与部署沙箱，独立检查脚本开关、授权与交互审批，不能借由 CLI 原生命令视为已支持。

脚本回调在审批前后核对同一版本，执行前持久化调用号。对不能确定结果的外部执行不自动重放。strict 权限下 CLI 工作区保持只读，平台动态操作逐次审批。CLI 创建、保存和只读 MCP 已通过真实进程验证，脚本成功回调以模拟隔离档位验证，未覆盖真实容器部署。

### 4.5g 单工具 MCP 与原生 Shell

#### 1. 原生目录边界

保留按用户、智能体及会话隔离的 HOME、CODEX_HOME、认证来源和工作区。取消为压缩工具数量而设置的原生技能黑名单及整组功能禁用。原生技能、插件、应用、联网、子智能体仍受版本可用性、来源、网络和管理员策略限制。原生用户技能仅来自当前用户已授权目录，项目技能仅来自当前项目。安装位置必须隔离并明确持久化范围，不回写服务器个人目录。校验 skills/list 中各来源和实际路径，替代“所有技能都禁用”的断言。无法排除越界来源时拒绝不安全启动。同名项目按来源选择，不覆盖原生 skill-creator。平台投射目录不放入自动扫描根。

#### 2. 唯一的平台工具

按 Run 选择版本化 MCP 协议。MCP Server 名为 `nexus`，有权限时 `tools/list` 仅返回 `toolbox`。工具描述列出有权限的能力类别，不把每个定义、技能目录和正文打进提示词。旧 stateless 长期端点保持只读，不能接受新协议的写请求。

文档用 `nexus.toolbox` 表示服务和工具的组合。调用时 `tools/call` 的 `params.name` 固定为 `toolbox`，`params.arguments.action` 选择 search、load 或 call。三个动作共用一个工具名。示例为搜索技能时的请求参数。

```json
{"name":"toolbox","arguments":{"action":"search","type":"skill","query":"文本统计"}}
```

| action | 参数 | 返回与授权 |
| --- | --- | --- |
| search | query、type（all、tool、skill）、limit、cursor | 只返回当前主体可见的来源、稳定标识、版本、说明和命中工具的参数约束。分页和字节数受限 |
| load | name 或技能稳定标识，可选 version 和来源 | 校验可见性、版本、构建与完整性。返回当前沙箱内 root、entry、可用解释器、允许的资源清单、依赖提示和可执行状态。无脚本的技能不要求解释器 |
| call | name、arguments、可选请求幂等标识 | 仅分派已登记且已授权的业务动作，返回业务结果、引用或产物标识。不接受任意函数、URL 代理、命令、脚本路径执行或嵌套转发 |

服务端按动作校验必填项、互斥字段、额外字段及实际参数 Schema。每次调用复核当前 Run、租户、用户、智能体、资源、版本和操作权限。搜索结果和模型输入均不能充当授权。call 支持 knowledge、memory、history、schedule、经批准的跨智能体 task、已注册的领域操作和 skill.import。业务处理器由应用入口注入，通用包不导入观澜。普通本地委派与联网优先使用原生能力。未实现的金融工具和规划占位技能不标为可执行。

写操作使用独立 Run 授权范围和持有租约的 Worker 审批流程。参数摘要包含动作、目标、版本、内容和主体。拒绝、超时、无人值守或审批后变化均不执行。按调用号及参数摘要防重放，审计实际动作，不能给整个 `toolbox` 一次性放行。MCP 凭据留在受控传输层，终端及脚本不可见。终态立即撤销。

#### 3. 按需投射流程

1. MCP 服务向当前 Run 的 Worker 发送已验证的加载请求。Worker 持租约解析平台不可变版本和文件清单。API 不假定与 Worker 共享文件路径。取消、过期或租约丢失时停止准备。
2. 在隔离执行环境预留只读挂载根，宿主从沙箱外准备临时目录。拒绝绝对路径、穿越、符号链接、重解析点和哈希不符的内容。校验后原子发布，沙箱内探测入口和解释器可读。只有实际可见才返回成功。不得仅用可写工作区内的普通目录或软链接模拟只读。
3. 路径按租户、用户、智能体、会话、Run、技能 ID 与版本隔离。回包只给出沙箱内路径。示例为 /skills/s1/v2/SKILL.md、/skill-envs/e1/bin/python。Windows 返回经验证的本地沙箱路径，不拼接未经转义的用户命令。重复加载同版本可复用，同名不同来源不冲突。
4. 发布阶段根据锁文件、解释器版本、OS、架构、基础环境及策略构建 Python 或 Node.js 依赖。只复用符合隔离范围的只读构建产物，验证目标环境兼容性。执行期间不自动联网安装。失败时标注不可执行，已有可用版本继续有效。
5. Codex 原生读取入口和附件。示例流程为 search 查找 text-stats，load 获得根目录和解释器，再由原生 Shell 使用解释器运行 scripts/count.py 并通过 stdin 输入文本。标准输出、错误和退出状态走原生事件，产物仅从授权 outputs 收集。禁止向脚本注入数据库、行情或 MCP 密钥。
6. 撤权、取消、分支、恢复、终态或 Worker 崩溃时停止新访问，终止相关进程、解除投射并回收临时目录。无法可靠撤挂时销毁隔离环境，不继续复用线程。已读内容无法撤回，后续重放必须复查来源，禁止把失权内容注入新请求。

#### 4. 执行模式

| 模式 | 允许 | 必须验证 |
| --- | --- | --- |
| 只读 | 原生只读文件访问，不开放通用命令 | 文件系统只读不能阻止执行。CLI 只能用 Shell 读文件时明确提示不支持，禁止悄悄放开命令 |
| 受控执行 | 原生 Shell 发起、外层强制限制到获准脚本和参数 | 需要可验证的系统级执行限制。不能以提示词、命令前缀或目录只读替代。未验证则不开放执行 |
| 完整终端 | Codex 原生 Shell 在隔离范围内运行普通命令和授权脚本 | 明确授权任意命令风险，限制文件、网络、资源和进程。可读源码可被复制，不能承诺逐脚本强制审批 |

缺少执行资格时不给出受限脚本或解释器。需要强制逐脚本授权的智能体不得切换到完整终端绕过限制。执行环境不匹配时返回明确原因，禁止静默改为宿主本地执行、MCP run 或旧 Worker 脚本回调。

#### 5. 原生创建与平台导入

原生 skill-creator 在允许写入的工作区创建目录，本地安装由原生策略控制。用户指定目录后，示例请求为 `{"action":"call","name":"skill.import","arguments":{"path":"skills/my-analysis"}}`。路径相对当前工作区。Worker 校验目录归属、文件类型、大小、依赖和内容，拒绝跨目录链接、凭据及未授权覆盖。取不可变快照并扫描，写入个人草稿。平台展示差异和风险，用户确认后复核摘要与基线再发布，企业共享仍走审核。禁止扫描整个 HOME 或自动发布。

#### 6. 迁移与退出条件

策略摘要包含协议版本、原生来源、权限模式、挂载实现和能力范围。旧线程策略变化时冷启动。先按部署和租户验证新协议，再放量。旧 Run 的 4.5e/f 回调仅用于安全完成已开始的流程。回退只影响新 Run，不恢复旧令牌或权限，不重放外部副作用。保留版本、草稿、审计和产物。真实 CLI 与隔离环境分别验收，未通过的平台标注不可用。

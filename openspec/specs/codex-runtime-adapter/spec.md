# Spec: codex-runtime-adapter

## Requirements

### Requirement: Codex App-Server Capability Probing and Gating
系统 MUST 支持探测 `codex` CLI 版本与 `app-server` `initialize` 协议能力，并以 `supported | unsupported | unverified` 三态能力矩阵对外报告 Codex 运行时能力；当部署未启用 `[codex].enabled`、CLI 缺失或版本低于 `0.125.0` 时，系统 MUST 拒绝执行 Codex Run 并返回稳定错误码，且不得将未验证的 `network_control` 能力报告为 `supported`。

#### Scenario: CLI 版本满足门槛且握手成功
- **WHEN** `codex --version` 返回 `>= 0.125.0` 且 `app-server` 完成 `initialize` / `initialized` 握手
- **THEN** 能力探测器返回 `text_stream`、`approvals`、`cancel`、`conversation_resume`、`native_shell`、`native_file_write` 为 `supported`，`steer` 与 `execution_resume` 为 `unsupported`，`network_control` 为 `unverified`

#### Scenario: CLI 缺失或版本过低
- **WHEN** `codex` 二进制不存在或版本低于 `0.125.0`
- **THEN** 能力探测器将执行能力标记为 `unsupported`，运行该智能体时以稳定错误码 `runtime_unavailable` 失败

### Requirement: Agent Resource Compatibility Validation for Codex Runtime
平台在创建或更新 `runtime_type = "codex"` 的智能体时 MUST 校验绑定资源与运行时能力的兼容性：允许绑定知识库、兼容技能及平台无状态只读工具白名单内的工具，拒绝绑定仅限 Native 进程内循环的有状态工具或要求 `unverified`/`unsupported` 能力的资源。

#### Scenario: 绑定知识库与只读检索工具的 Codex 智能体保存成功
- **WHEN** 用户创建 `runtime_type = "codex"` 的智能体并绑定知识库与 `search_knowledge`、`read_document` 工具
- **THEN** 平台校验通过并持久化智能体配置

#### Scenario: 绑定仅 Native 内部工具被拒绝
- **WHEN** 用户为 `runtime_type = "codex"` 的智能体绑定 `delegate_task`、`todo` 或 `schedule_manage`
- **THEN** 平台拒绝保存并返回 422 配置错误，说明该工具不支持 Codex 运行时

### Requirement: Session Thread Mapping, Resume and Fork
平台 MUST 在 `runtime_session_bindings` 中维护 `session_id` 与 Codex `thread_id` 的映射，并在工作区之外的受控目录隔离每个会话的 `CODEX_HOME`。新会话首次运行使用 `thread/start`；续聊使用 `thread/resume`（若恢复失败则回退为携带已授权历史上下文种子的 `thread/start`）；完整会话分支在首次运行时通过 `thread/fork` 派生独立线程，消息截断分支从平台截断后的已授权历史启动新线程。

#### Scenario: 同一会话多轮对话恢复已有线程
- **WHEN** 已绑定 `thread_id` 的 Codex 会话提交第二轮用户消息
- **THEN** 适配器调用 `thread/resume` 恢复原 `thread_id` 并执行新 Turn，不丢失上一轮线程上下文

#### Scenario: 完整会话分支触发 thread/fork
- **WHEN** 用户对已完成的 Codex 会话执行分支并在新分支会话发起首轮运行
- **THEN** 适配器基于源 `thread_id` 调用 `thread/fork`，将返回的新 `thread_id` 绑定到分支会话，原会话线程不受影响

### Requirement: Unified Event, Transcript, Trajectory and Terminal State Projection
Codex 适配器 MUST 将 `app-server` 的流式通知与终态映射为平台统一事件、消息历史、工具调用记录与轨迹快照，且子进程异常退出或流结束无终态时必须归为 `interrupted` 或 `failed`，不得静默当作成功完成。

#### Scenario: 流式文本、工具调用与用量投影
- **WHEN** Codex Turn 依次发出思考增量、命令/MCP 工具 `item/started` 与 `item/completed`、文本增量、`thread/tokenUsage/updated` 及 `turn/completed(status="completed")`
- **THEN** 平台持久化对应的 `reasoning.*`、`tool.started` / `tool.completed`、`message.completed`、`usage.updated` 与 `run.completed` 事件，同时在 `messages`、`tool_invocations` 和 `run_trajectory_records` 中写入完整配对记录

#### Scenario: 用户取消触发 turn/interrupt
- **WHEN** Codex Turn 运行中收到平台取消信号
- **THEN** 适配器向 `app-server` 发送 `turn/interrupt`，等待中断收尾并清理子进程组，Run 终态记录为 `cancelled`；若非用户取消而由进程退出或服务端中断结束，Run 终态记录为 `interrupted`

### Requirement: In-Flight Approval Bridge and Immediate Grant Revocation
Codex 适配器 MUST 将 `commandExecution` 与 `fileChange` 的审批请求桥接为平台 `ActionApprovalRecord` 与 `approval.requested` 事件，并在当前 Worker 持有租约期间在线等待用户审批或取消；会话级放行（`remember="session"`）MUST 完全由平台 `ActionGrantRecord` 逐次复核驱动，适配器不得向 Codex 发送 `acceptForSession` 以确保撤销授权在下一次调用立即生效；沙箱提权请求（`item/permissions/requestApproval`）MUST 一律拒绝。

#### Scenario: 命令审批批准与拒绝
- **WHEN** Codex 发起 `item/commandExecution/requestApproval`
- **THEN** Run 进入 `waiting_approval` 且发出 `approval.requested`；用户批准后 Worker 被唤醒并回复 `accept` 使 Turn 继续，用户拒绝后回复 `decline` 且工具记录标记为拒绝

#### Scenario: 会话级放行在撤销后立即失效
- **WHEN** 用户以 `remember="session"` 批准某类 Codex 操作，随后在会话中撤销该 `ActionGrant`，之后 Codex 再次请求同类操作审批
- **THEN** 撤销前的第二次同类请求由适配器查库自动回复 `accept` 并记录审计 `approval.grant_used`；撤销后的请求重新进入 `waiting_approval` 等待用户审批

### Requirement: Subprocess Isolation and Run-Scoped MCP Tool Bridge
Codex 子进程 MUST 使用白名单净化环境变量启动，并通过 `workspace-write` 沙箱将原生文件写入与命令执行限制在当前会话工作区内；平台工具 MUST 通过绑定当前 Run 主体身份、知识库范围与只读工具白名单的临时 MCP Bearer 令牌暴露，Run 进入终态后该令牌立即失效。

#### Scenario: 跨进程 MCP 临时令牌鉴权与终态失效
- **WHEN** 运行中的 Codex Run 持临时 `nxr_` Bearer 令牌访问 `/mcp/{run_id}` 调用已绑定的 `search_knowledge`，以及在该 Run 结束后再次持同一令牌访问
- **THEN** 运行期间仅能检索当前 Run 用户有权访问且绑定在智能体范围内的知识库；Run 结束后的访问立即返回 `401 unauthorized`

### Requirement: 智能体级 Codex 配置
编辑器 SHALL 区分 Native 和 Codex，只有 Codex 展示基础指令、启动超时、强制严格隔离和禁止命令联网。

#### Scenario: 发布和执行
- **WHEN** 智能体发布后由 Codex 执行
- **THEN** 使用版本中显式配置的指令和 1–120 秒启动超时，未设置的参数继承部署配置，不能放宽部署隔离或网络限制。

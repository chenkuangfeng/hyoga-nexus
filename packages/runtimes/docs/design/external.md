# Codex 协议与权限

- **集成方式**：通过 stdio 直连 `codex app-server`，以双向 JSON-RPC 处理反向审批和细粒度事件。
- **版本**：锁定 CLI 最低版本门槛 `>= 0.125.0`；启动及能力接口读取 `--version` 与 `initialize` 握手能力，未启用或不满足门槛则能力标记 `unsupported`。
- **会话**：平台 `session_id` ↔ Codex `thread_id`，记录在 `runtime_session_bindings`，`CODEX_HOME` 隔离于会话工作区之外的 `<workspace_root>/.codex_homes/<tenant_id>/<session_id>`。`thread/resume` 恢复续聊（仅明确缺失时回退携带授权历史种子的 `thread/start`），完整尾部会话分支在启动前仅复制绑定线程的 rollout 后调用 `thread/fork`，消息回退清除旧绑定。
- **事件映射与在线审批**：`item/agentMessage/delta` → `message.delta`；`item/reasoning/*Delta` → `reasoning.delta`；`item/started` / `item/completed`（命令、文件变更、MCP/动态工具）→ `tool.started` / `tool.completed`（或 `tool.failed`）并写入 Turn 级 `run_trajectory_records`；命令与文件变更审批结合 `tool_access` 与参数守卫（`CRITICAL` 硬拒绝、`HIGH` 必审）转为在线驻留 `approval.requested`（保持活跃 Worker 租约并暂停活跃时长计时），会话级放行（`remember="session"`）存入平台 `action_grants` 并由适配器逐次查库回复单次 `accept` / `decline`（不向 Codex 发送 `acceptForSession`，确保平台撤销授权立即生效）；`item/permissions/requestApproval` 一律回复空权限拒绝提权；`thread/tokenUsage/updated` → `usage.updated`；`turn/completed` → 终态映射表。
- **取消**：`turn/interrupt`，用户取消收敛为 `cancelled`，进程异常退出或服务端中断收敛为 `interrupted`。`turn/steer` 保持 `unsupported`。
- **原生能力约束**：只读任务使用 `read-only` 且不追加可写目录，必须确认线程策略后才能启动 Turn。普通任务通过 `sandbox_mode="workspace-write"` 限制在当前会话 `workspace/` 与 `outputs/` 目录内；多用户场景禁止 `full-access`。`network_control` 在未强约束前标记 `unverified`，禁止绑定声明需要 `network_control` 的技能。
- **平台工具**：经 `/mcp/{run_id}` 无状态只读端点暴露，Worker 按 Run 签发绑定当前主体、空间、知识库范围与已启用只读工具白名单的 `nxr_` 临时 Bearer 令牌，Run 进入终态后立即失效；平台每次复核权限，不信任模型传入的 tenant 或 user 标识。
- **传输**：只使用 stdio。WebSocket 为实验性，不启用。`-32001` 过载错误使用指数退避与抖动，并计入 `model_attempts` 预算。

跨 Runtime 续接遵循[会话绑定与授权](../../../platform/docs/design/codex.md)。

## 参考实现

Hermes `codex_app_server.py`（JSON-RPC over stdio、initialize 握手、版本门槛）；官方 `openai-codex` SDK 与 App Server 文档（实施时重新核对）；octop-harness（经 ACP 委派外部编程智能体：`acp/` 客户端、服务与权限处理，`builtin/tools/acp_runner.py` 委派工具）。

Hermes Agent（`agent/transports/codex_app_server.py`）；官方 `openai-codex` SDK 与 App Server 文档；Octop（`infra/agents/settings/acp.py` 与出站 ACP Runner：经 Agent Client Protocol 委派 Codex，仅参考协议形态）；octop-harness（`acp/` 客户端、服务与权限处理，`builtin/tools/acp_runner.py` 委派工具）。

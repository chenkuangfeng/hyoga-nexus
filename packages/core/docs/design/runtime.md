# 运行时契约

```python
class AgentRuntime(Protocol):
    def describe_capabilities(self) -> RuntimeCapabilities: ...
    async def start(self, request: RunRequest, ctx: RunContext) -> RuntimeHandle: ...
    def stream(self, handle: RuntimeHandle) -> AsyncIterator[RunEvent]: ...
    async def respond(self, handle: RuntimeHandle, decision: ApprovalDecision | UserInput) -> None: ...
    async def cancel(self, handle: RuntimeHandle, reason: str) -> None: ...
    async def resume(self, snapshot: RunSnapshot, ctx: RunContext) -> RuntimeHandle: ...
```

- `RunRequest`：run_id、session_id、agent_version_id、用户消息、附件引用、模型配置引用、已解析的资源清单（只读快照）、预算、工作区句柄、凭据句柄（不含明文）。
- `RunContext`：主体、空间，以及每次工具调用时重新查询授权的校验函数。
- `RuntimeCapabilities`：每项取值 `supported | unsupported | unverified`，包括 `text_stream`、`tool_bridge`、`mcp`、`skills`、`approvals`、`cancel`、`conversation_resume`、`execution_resume`、`steer`、`native_shell`、`native_file_write`、`network_control`。能力按安装版本和当前配置验证。

**统一事件（RunEvent）**：`run.started`、`message.delta`、`message.completed`、`reasoning.summary`（可选，默认不展示原文）、`tool.started`、`tool.completed`、`approval.requested`、`approval.resolved`、`input.requested`、`artifact.created`、`usage.updated`、`run.completed`、`run.failed`、`run.cancelled`、`run.interrupted`。

- 事件先持久化后推送；同一 Run 内 `sequence` 单调递增；`event_id` 全局唯一。
- 进程退出、连接断开或流结束但无终态，归为 `interrupted` 或 `failed`。
- 有副作用的工具结果未知时，执行记录标记为 `unknown`，会话阻塞，不自动重放（见[派发账本](../../../platform/docs/design/persistence.md)）。

**终态映射**：

| 统一状态 | Codex app-server | Claude Agent SDK | Native |
|---|---|---|---|
| completed | `turn/completed`，`status=completed` | 结果消息且无错误（实施时核对） | `StepOutcome` 完成 |
| interrupted | `turn/completed`，`status=interrupted` | 取消确认（实施时核对） | 取消已生效 |
| failed | `turn/completed`，`status=failed` | 错误结果（实施时核对） | 异常或预算耗尽 |
| 工具 declined | commandExecution/fileChange 最终 `declined` | 权限拒绝（实施时核对） | 网关拒绝 |

## 参考实现

DeepSeek Harness `packages/core/agent-loop`（事件溯源、能力接缝）；Hermes（执行后端接缝）。取舍：自研契约，不依赖厂商 SDK。

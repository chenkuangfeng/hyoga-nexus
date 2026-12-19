# Claude Code（规划）

以下为待核对的目标契约，所有能力保持 `unverified`。

- **集成方式**：`ClaudeSDKClient`，支持自定义工具与 Python 回调钩子。
- **权限**：`can_use_tool` 回调作为审批入口，映射到 `approval.requested`。`allowed_tools` 只做自动批准、不隐藏工具，因此禁用原生工具必须用 `disallowed_tools`。
- **会话**：首次回复记录 session id；后续 `resume`；`fork_session` 用于分支。
- **系统提示**：SDK 在首次请求记录并复用，平台提示变化只在新会话生效。
- **原生工具**：Bash、Edit、Read 等必须通过 `disallowed_tools` 或 `can_use_tool` 限制；无法限制的工具不允许绑定到该 Runtime。
- **依赖**：本机需安装 Claude Code CLI，版本与 SDK 配套；账号与模型权限单独验证。

## 参考实现

官方 `claude-agent-sdk`（无开源参考实现）；octop-harness `acp/`（经 ACP 委派 Claude Code，仅参考协议形态）。实施前须读官方文档并锁定版本，未核对的行为保持 `unverified`。

官方 `claude-agent-sdk`（无开源参考实现，实施前核对官方文档）；Octop（出站 ACP Runner 委派 Claude Code，仅参考协议形态）；octop-harness（`acp/` 客户端、服务与权限处理，`builtin/tools/acp_runner.py` 委派工具）。

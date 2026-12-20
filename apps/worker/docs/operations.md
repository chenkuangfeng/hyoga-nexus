# Worker 运行与排查

安全内置工具为 `ask_user`、`update_working_checkpoint`、`propose_memory_draft`。先由管理员调用 `POST /api/v1/tenants/{tenant_id}/tools/{name}/enable` 登记，再在 Agent 中以 `kind=tool`、`resource_id=工具名`、`resource_version_id=v1` 显式绑定并发布。登记本身不授予调用权限，执行前继续复核 Tenant、主体、Run、绑定和 grant。

自定义 Python 工具在应用组合入口通过 `ToolRegistry` 注册；处理器接收可信 `ToolContext` 和取消信号，显式声明副作用、deadline 和公开输出投影。不得注册阻塞宿主命令或把普通 Python 函数称作沙箱。

缺少协议/Runtime 时以 `runtime_not_configured` 失败；外部 Codex 运行时未在 `[codex]` 启用或本机 `codex` CLI 版本不满足门槛（`>= 0.125.0`）时以 `runtime_unavailable` 失败；凭据不可用时为 `model_credential_unavailable`。收到进程停止信号会取消当前受控执行；可能发生但结果未知的副作用标记 interrupted，不自动重试。Claude Code 运行时与外部凭据保险库仍未接入。模型请求默认只允许公网 HTTPS；可信私有模型需部署端在 `configs/nexus.toml` 的 `[model_network].private_host_allowlist` 中显式配置，API 与 worker 使用相同文件。

## 对话上下文装配

启动新版本前在仓库根执行 `uv run alembic -c alembic.ini upgrade head`。上下文使用版本化来源账本；旧记忆/技能快照会按当前权限重建，无法追溯注入来源的旧执行历史保留在存储与审计中，但不直接回放给模型。Run 等待恢复时继续复用已保存的插件资料，并校验工具 schema；来源撤权、删除或禁用会阻止继续发送旧内容。

受信任的应用扩展通过 `ProviderRegistration` 与 worker 的 `context_providers` 组合参数提供具名资料，具体接口与生命周期见 [设计说明](design.md)。提供方实例应无 Run 状态，依赖由输入显式传入，不在实例上保存上一位用户的内容；普通提供方不能提升 system 角色或扩展工具授权。

## 运行失败原因

运行记录同时提供稳定的 `error_code`、受控的 `error_details` 和平台生成的 `error_message`；聊天中的实时提示与历史回放按这些分类解释失败，不回显供应商原始异常。

| 原因 | 排查重点 |
| --- | --- |
| `max_seconds` | 总活跃时长，含模型等待、重试与工具执行，不含等待用户/审批；界面按分钟显示，默认 10 分钟 |
| `max_rounds` / `max_model_attempts` | 模型回合与真实请求次数分别计数；同一回合可调用多个工具，传输重试计入请求次数 |
| `max_tokens` / `input_tokens` / `request_tokens` | 区分累计 Token 达上限、下一次输入放不下和剩余额度不足，不凭累计数字猜测 |
| `max_errors` / `tool_repeats` / `tool_failures` | 区分累计工具错误、相同调用反复无进展与同一工具连续失败 |
| `worker_shutdown` | Worker 关闭或服务重启导致中断，区别于用户主动取消 |
| `worker_lease_lost` / `worker_monitor_failed` | 检查任务租约、心跳、数据库与事件通道连接 |
| `model_timeout` / `runtime_timeout` | 模型超时与内部操作超时；只有对应 Run 截止器到期才报告总活跃时长耗尽 |

例如预算为 600 秒、实际用了 603 秒时，界面显示“Run 活跃执行时长已耗尽：已用 10.05 分钟，上限 10 分钟”，并保留错误码 `budget_exhausted`。旧记录没有具体来源时明确说明未记录，不事后改写。未知内部错误日志按 Run ID 记录异常类型及代码位置，不记录原始异常文本或局部变量。

部署前执行 `uv run alembic -c alembic.ini upgrade head` 升级运行诊断字段，随后重启 API / worker 并部署新前端。已有显式时长设置和已提交 Run 的快照继续保留原值。

上下文摘要可使用独立模型版本。worker 授权解析该模型的 `context_window_k` 后通过中立能力契约提供给 Runtime；未配置窗口时保守使用 Run 窗口。摘要仍共享 Run 的用量、请求次数与活跃时间预算；主模型切换恢复不会绕过来源授权。部署此版本前执行根目录的 Alembic 升级命令，增加压缩恢复状态和检查点元数据。

## Codex 启动与中断自检

使用与 Worker 相同的系统账号和环境，在仓库根目录运行。第二条命令中的 RUN_UUID 替换为失败记录的 Run ID，仅供有部署数据库读取权限的管理员使用。

```shell
uv run --locked python -m nexus_worker.codex_check
uv run --locked python -m nexus_worker.codex_check --run-id RUN_UUID
```

- `probe.initialize=ok` 表示 CLI 能用临时目录、回环地址、`[codex.feature_keys]` 加固开关和模拟凭据完成初始化，`probe.declared` 回显部署声明的能力。自检不创建回合，不调用模型或工具，不验证供应商连通性、真实密钥和 MCP 服务。`diagnostic=configuration` 表示 CLI 拒绝了某个配置键（0.178.0 起未知键会直接退出），按 `codex features list` 调整 `[codex.feature_keys]` 后重试。`custom_mode=true` 时自检还会校验 `prompt_profile` 对应的工具说明档案是否存在。Windows 服务账号的 PATH 可能与管理员终端不同，可在 `[codex].codex_bin` 填写可执行文件绝对路径。
- `run.recorded` 是原 Run 留下的受控诊断，`model_started` 只表示写入过模型开始事件。该事件早于发送 `turn/start`，不能证明模型已收到请求。`current_protocol` 是原 Run 绑定的模型**当前**协议，模型编辑后可能与故障发生时不同。
- `uses_bridge=true` 表示 Worker 按模型配置自动转换 Chat Completions 或 Anthropic Messages。保留真实的供应商协议，更新并重启 Worker 后发起新 Run。自检只验证 CLI 启动，不测试上游。不要只改协议名称而不确认服务支持。
- 断开阶段依次为 `initialize`、`thread`、`turn_start`、`turn`。记录中有 `exit_code` 时为清理前观测到的退出状态，负值可代表 POSIX 信号。未取得退出码时不能据此认定进程已退出。按 Run ID 核对 Worker 日志与工具副作用后再决定是否重试。

自检返回 0 表示所选检查通过。非零时查看输出 JSON 中的 `error`。自检不输出原始 stderr、供应商地址、密钥或消息内容。

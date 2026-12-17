# Nexus Worker

worker 领取平台 Outbox，按智能体 `runtime_type` 装配 Native Engine 或外部 Codex `app-server` 运行时适配器（`nexus_worker/codex.py`），并通过短事务保存消息、工具状态、轨迹与事件。运行：

```bash
uv run python -m nexus_worker
```

**并发**：一个 worker 进程在一个事件循环里以协程并发执行最多 `[worker].max_concurrent_runs`（默认 32）个 Run，同一会话仍按先进先出一次一个，实际并发还受 `[platform].max_concurrent_sessions` 限制。模型 Profile 可用 `options.max_concurrency` 限制同一进程内的在途请求；未设置时使用 `[model].max_concurrency` 部署默认值（默认 `0`，表示不设静态上限）。同步的数据库调用走 `db_threads` 个线程的专用线程池，不阻塞循环；SQLite 单写者，有效并发固定为 4。要用多核就多开 worker 进程。

**角色与后台作业**：`uv run python -m nexus_worker --role all` 同时执行 Run 与后台作业；`--role run` 只执行 Run，`--role background` 只领取 `background_jobs`（以及渠道轮询、沙箱回收等必要 supervisor）。后台作业按 `[background]` 的 `knowledge`、`wiki`、`graph`、`memory`、`maintenance`、`delivery`、`automation` lane 独立限流，使用租约、心跳、重试和协作取消。生产建议把两类角色分开部署；Run 任务量很大时后台工作仍能按自己的并发继续执行。

**嵌入模式**：在 `configs/nexus.toml` 设 `[deployment].mode = "embedded"`，API 进程在 lifespan 中启动一个 worker 线程（`nexus_worker/embedded.py`），线程里一个事件循环，Run 以协程并发，无需单独启动 worker 与 Redis。worker 使用独立的数据库引擎与连接池，API 请求高峰不会饿死 Run 的心跳。循环异常会在停顿后自动重启，API 停止时优雅退出。嵌入模式只能配一个 API 进程；多机或需要重启不中断 Run 时使用默认的 `split`，并按需配置 `[run_events].backend = "redis"`。

在仓库根目录运行上述命令，配置步骤见[项目入口](../../README.md#本地开发)。API 与 worker 自动读取同一个 `configs/nexus.toml` 中的 `[database].url`，启动前运行 `uv run alembic -c alembic.ini upgrade head`。SQLite 用于本轮隔离测试；PostgreSQL 部署验收仍待目标环境执行。

推荐通过前端「用户设置 → 模型供应商」创建供应商、填写 API 地址与 Key，添加账号可用模型，并设置个人/空间默认模型。管理员先在 API 与 worker 共用的 `configs/nexus.toml` 的 `[security]` 中配置相同的 `credential_encryption_key`（Fernet 格式），随后重启服务；主密钥不进入仓库。可以在本地安全终端生成后保存到部署秘密管理中：

```bash
uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

完成 `uv run alembic -c alembic.ini upgrade head` 后可保存设置。不要反复生成并覆盖已有主密钥，否则现有密文无法解析。设置页提供测试连接和创建/发布 Native 智能体；测试可能产生少量费用。更换模型地址需要新 Key，旧版本保留旧地址和凭据；同地址替换 Key 会应用于已有引用的后续调用。

既有环境凭据方式仍可通过平台 `/docs` 创建：

1. 创建 `environment` 类型凭据引用，handle 为 `env://NEXUS_MODEL_API_KEY`。引用不包含秘密值。
2. 在 `configs/nexus.toml` 的 `[model_credentials]` 中添加 `NEXUS_MODEL_API_KEY = "..."`。表中的名称即白名单，未列出的名称无法解析；不将真实值写进仓库或聊天。
3. 模型配置 `provider` 按供应商命名，`model_name` 填账号实际可用的模型，`options` 设置 `{"protocol":"openai_chat_completions","base_url":"https://api.openai.com/v1"}`，并关联凭据引用。兼容供应商须验证支持流式工具调用、usage 和 `max_completion_tokens`。
4. 创建并发布 Native Agent，选择该模型版本，配置预算；前端选择已发布智能体新建会话。

安全内置工具为 `ask_user`、`update_working_checkpoint`、`propose_memory_draft`。先由管理员调用 `POST /api/v1/tenants/{tenant_id}/tools/{name}/enable` 登记，再在 Agent 中以 `kind=tool`、`resource_id=工具名`、`resource_version_id=v1` 显式绑定并发布。登记本身不授予调用权限，执行前继续复核 Tenant、主体、Run、绑定和 grant。

自定义 Python 工具在应用组合入口通过 `ToolRegistry` 注册；处理器接收可信 `ToolContext` 和取消信号，显式声明副作用、deadline 和公开输出投影。不得注册阻塞宿主命令或把普通 Python 函数称作沙箱。

缺少协议/Runtime 时以 `runtime_not_configured` 失败；外部 Codex 运行时未在 `[codex]` 启用或本机 `codex` CLI 版本不满足门槛（`>= 0.125.0`）时以 `runtime_unavailable` 失败；凭据不可用时为 `model_credential_unavailable`。收到进程停止信号会取消当前受控执行；可能发生但结果未知的副作用标记 interrupted，不自动重试。Claude Code 运行时与外部凭据保险库仍未接入。模型请求默认只允许公网 HTTPS；可信私有模型需部署端在 `configs/nexus.toml` 的 `[model_network].private_host_allowlist` 中显式配置，API 与 worker 使用相同文件。

## 模块文档

- [功能需求](docs/requirements.md)
- [模块设计](docs/design.md)

## 对话上下文装配

启动新版本前在仓库根执行 `uv run alembic -c alembic.ini upgrade head`。上下文使用版本化来源账本；旧记忆/技能快照会按当前权限重建，无法追溯注入来源的旧执行历史保留在存储与审计中，但不直接回放给模型。Run 等待恢复时继续复用已保存的插件资料，并校验工具 schema；来源撤权、删除或禁用会阻止继续发送旧内容。

受信任的应用扩展通过 `ProviderRegistration` 与 worker 的 `context_providers` 组合参数提供具名资料，具体接口与生命周期见 [设计说明](docs/design.md)。提供方实例应无 Run 状态，依赖由输入显式传入，不在实例上保存上一位用户的内容；普通提供方不能提升 system 角色或扩展工具授权。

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

- `probe.initialize=ok` 表示 CLI 能使用临时目录、回环地址和模拟凭据完成初始化。自检不创建回合，不调用模型或工具，不验证供应商连通性、真实密钥和 MCP 服务。Windows 服务账号的 PATH 可能与管理员终端不同，可在 `[codex].codex_bin` 填写可执行文件绝对路径。
- `run.recorded` 是原 Run 留下的受控诊断，`model_started` 只表示写入过模型开始事件。该事件早于发送 `turn/start`，不能证明模型已收到请求。`current_protocol` 是原 Run 绑定的模型**当前**协议，模型编辑后可能与故障发生时不同。
- `codex_model_protocol_unsupported` 表示自定义供应商协议不兼容。使用平台模型时，在模型设置中选择支持 OpenAI Responses 的端点并绑定给智能体。供应商只提供 Chat Completions 或 Anthropic Messages 时可使用 Native。不要只改协议名称而不确认服务支持。
- 断开阶段依次为 `initialize`、`thread`、`turn_start`、`turn`。记录中有 `exit_code` 时为清理前观测到的退出状态，负值可代表 POSIX 信号。未取得退出码时不能据此认定进程已退出。按 Run ID 核对 Worker 日志与工具副作用后再决定是否重试。

自检返回 0 表示所选检查通过。非零时查看输出 JSON 中的 `error`。自检不输出原始 stderr、供应商地址、密钥或消息内容。

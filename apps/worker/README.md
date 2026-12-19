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

## 模块文档

- [功能需求](docs/requirements.md)
- [模块设计](docs/design.md)
- [工具注册、上下文装配、运行失败与 Codex 自检](docs/operations.md)

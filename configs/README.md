# 部署配置

在仓库根目录将 `nexus.example.toml` 复制为 `nexus.toml`，填写 `[database].url` 及其他需要的段落。真实文件已被 Git 忽略，不提交凭据。API、worker 与 Alembic 启动时自动读取该路径；所有部署配置只来自此文件，环境变量与 `.env` 不再生效。修改后重启服务生效。

```toml
[database]
url = "postgresql+psycopg://nexus:CHANGE_ME@127.0.0.1:5432/nexus"
```

从仓库根目录执行 `uv run python -m nexus_worker`、`uv run uvicorn nexus_api.main:app --reload` 或 `uv run alembic -c alembic.ini upgrade head`。worker 可用 `--role run|background|all` 选择只跑 Run、只跑统一后台作业或两者。PowerShell 和 Bash 共用相同 TOML 格式。部署工作目录决定配置位置，相对 SQLite 路径也相对于该目录；SQLite 仅用于隔离验证，不能代替 PostgreSQL 部署验收。

数据库配置优先级：调用者显式 URL > 文件 `[database].url`。文件缺失或没有数据库字段会报配置错误，不回退其他来源；非法 TOML、错误类型及空连接串同样报错。Alembic 编程调用可通过 `Config.attributes["database_url"]` 显式注入测试连接串；不再使用 `alembic.ini` 的数据库默认值。错误不包含连接串或原始配置片段。

文件分段：`[database]` 数据库，`[auth]` 认证与 Cookie，`[logging]` 日志级别，`[security]` 凭据加密主密钥，`[model_credentials]` 模型供应商密钥（同时作为白名单），`[model_network]` 私有地址白名单，`[wecom]` 企业微信登录，`[platform]`、`[model]` 与 `[model_connection_pool]` 运行限制（`[model].max_concurrency` 是模型 Profile 未单独设置时的默认并发上限，`0` 表示不设静态上限），`[watchdog]` Run 停滞检测（只报告，不取消），`[knowledge]` 知识库内置存储目录（原文件与内置 SQLite 向量库）、单次上传上限、GraphRAG 通用参数（`graph_language` 产物语言，支持 `Chinese` / `English`；`graph_concurrent_requests` 构建内部并发 `1-32`、`graph_batch_size` 抽取批次大小 `1-1000`、`graph_max_tokens` 单次抽取输出上限 `256-65536`、`graph_reasoning_effort` GraphRAG 专属思考强度，默认 `auto` 跟随模型 Profile）、`graph_build_timeout_seconds`（单个 GraphRAG 构建整体超时，`0` 表示不设整体超时，默认 `7200`）、`graph_model_timeout_seconds`（单次 GraphRAG 模型或 Embedding 请求超时，默认 `300`）、Wiki 通用参数（`wiki_max_tokens` 单次合成输出上限 `256-65536`、`wiki_reasoning_effort` Wiki 专属思考强度、`wiki_retry_on_output_exhaustion` 是否在输出耗尽后重试一次、`wiki_retry_reasoning_effort` 重试强度，只允许 `none` / `minimal`），以及 `allow_tenant_local_stores`（默认 `false`：企业不能自建以服务器路径为存储的 `sqlite` 向量库与 `local` 原文件存储，只适合单企业部署时打开；企业配置的外部向量库、存储与图存储地址须为公网地址，私有地址须列入 `[model_network].private_host_allowlist`），`[background]` Run 之外统一后台作业的各 lane 并发、租约、心跳与轮询，`[sandbox]` 沙箱（默认启用并预置 `docker` / `local`，`allow_local` 缺省为 `true`；运维用 `[sandbox.profiles.<名字>]` 定义 `local` / `docker` / `bwrap` 档位，`default_profile` 在未声明档位时缺省为 `docker`，智能体按名字选择档位；`local` 在 Worker 当前环境直接执行，可用于生产，由 `allow_local = true` 控制，不要求开发认证或隔离报告；隔离后端须运行 `uv run python -m nexus_worker --sandbox-check [--profile 名字]` 并通过隔离验收，沙箱工具组才会出现，且仍需在智能体里打开；旧的扁平键仍有效，等同一个名为 `default` 的档位），`[web]` 联网工具组（默认关闭；`web_search` 的后端与密钥、`web_fetch` 的大小与超时限制），`[skills]` 技能（`allow_local_scripts` 内置技能的本地执行声明门禁；`builtin_dir` 内置技能目录，缺省 `skills`），`[codex]` 外部 Codex `app-server` 运行时（默认关闭，见下方配置）。用户模型与智能体配置仍保存在数据库中，不在此文件管理。

模型并发有两层：`[model].max_concurrency` 是同一 worker 进程内的部署默认值，模型 Profile 的非零 `options.max_concurrency` 覆盖它；两者都为 `0` 时不设静态上限，429 冷却和 AIMD 自适应并发仍然生效。GraphRAG 的产物语言、构建并发、抽取批次大小、单次输出上限和思考强度统一由 `[knowledge]` 的 `graph_*` 配置管理，知识库表单不再保存这些参数。`graph_reasoning_effort = "auto"` 跟随模型 Profile；设为 `none` 或 `minimal` 可只降低 GraphRAG 推理强度而不影响普通对话和智能体；设为 `off` 则不发送该字段。`graph_build_timeout_seconds` 限制一次完整 GraphRAG 构建，`0` 表示不设整体超时；`graph_model_timeout_seconds` 限制构建中的单次对话和 Embedding 请求。Wiki 的输出上限、思考强度和输出耗尽重试策略同样由 `[knowledge]` 的 `wiki_*` 配置管理；`wiki_max_tokens` 是单次调用上限，辅助调用仍取自身更小预算，`wiki_retry_on_output_exhaustion=false` 会关闭耗尽后的第二次调用。这些配置由 worker 在 GraphRAG 构建或 Wiki 合成时读取；修改后建议重启 worker，已有 GraphRAG 构建需重新构建才会使用新的参数。

`[background]` 按 `knowledge`、`wiki`、`graph`、`memory`、`maintenance`、`delivery`、`automation` 分配并发；不同 lane 互不阻塞。`[knowledge].index_concurrency` 只在 `[background].knowledge_concurrency` 未设置时作为兼容回退，`[deployment].background_concurrency` 已不再控制后台并发。管理端系统分组的 Job 页面可查看和停止当前租户的历史与运行中作业。

## 按规模选择的示例

`profiles/` 下有三份可直接复制为 `nexus.toml` 的起步配置，数值是按架构估算的，上线前请压测后调整：

| 文件 | 场景 | 部署 | 数据库 | 事件通道 |
| --- | --- | --- | --- | --- |
| [`profiles/dev.example.toml`](profiles/dev.example.toml) | 开发、个人 | `embedded`，一个 API 进程 | SQLite | `memory` |
| [`profiles/team.example.toml`](profiles/team.example.toml) | 几十人的团队，单机 | `embedded`（或 `split` 加一个 worker） | PostgreSQL | `memory`（`split` 时 `database`） |
| [`profiles/production.example.toml`](profiles/production.example.toml) | 32 核 128GB 的生产服务器 | `split`，4 个 API 进程加 8 个 worker 进程 | PostgreSQL | `redis` |

几条要记住的关系：`embedded` 只能配一个 API 进程（`memory` 通道在进程内）；多个 API 或 worker 进程必须用 `redis` 或 `database` 通道；`max_concurrent_sessions` 不应小于 worker 进程数乘以每进程的 `max_concurrent_runs`，否则会话上限先到；数据库连接池为线程数加 4，PostgreSQL 的 `max_connections` 要大于所有进程的连接池之和；SQLite 只有单写者，并发固定为 4。

## 模块文档

- [功能需求](docs/requirements.md)
- [模块设计](docs/design.md)
- [智能体配置预留](agents/README.md)
- [模型配置预留](models/README.md)
- [渠道配置预留](channels/README.md)

所有后端默认使用 `data/workspaces`，显式 `[sandbox].workspace_root` 优先。API 与 Worker 必须使用相同的根目录。

### Codex 登录与会话目录

用户根为 `tenants/<tenant>/users/<user>/`。用户级 `.codex/` 保留完整 CLI 状态，`home/`、`data/`、`skills/`、`sessions/<session>/{workspace,outputs}/` 直接位于用户根下，草稿镜像位于对应会话的 `drafts/`。

最小配置为 `[codex]` 下设置 `enabled = true`。默认从 PATH 查找 `codex`，用平台模型认证。可用 `bin` 指定程序，或用 `login_source` 指定包含 `auth.json` 的登录目录。登录来源与运行状态分离，禁止将其设置为共享工作目录。

### Codex 模式与技能

编辑器提示「平台定制暂不可用」时，检查 API 和 Worker 各自工作目录下的 `configs/nexus.toml`。确认已启用 Codex，并在已有 `[codex]` 段中设置 `capabilities.prompt_profile = "0.178.0"`，或在已有 `[codex.capabilities]` 段中设置 `prompt_profile = "0.178.0"`，两种写法选一种。档案名对应适配器[内置资源](../packages/runtimes/src/nexus_runtimes/adapters/codex/resources/)，按实际验证结果选择，不能直接照抄 CLI 版本号。自检通过后重新打开编辑器。

- `[codex.capabilities]` 的 `prompt_profile` 只控制平台定制提示词，两种模式都按绑定开放 MCP。按所装 CLI 的验证结果声明 `isolated_skills` 和 `steer`。
- `[codex.isolation]` 的 `enforce` 依赖隔离能力，`write_tenants` 依赖强制隔离。命令联网默认关闭，部署允许时用 `allow_command_network` 打开。智能体仅可收紧限制，启动超时默认 15 秒，可设 1–120 秒。
- CLI 加固键由适配器固定。升级后用 `uv run python -m nexus_worker.codex_check` 核对启动与握手。配置示例见 [nexus.example.toml](nexus.example.toml)。
- 两种提示词模式均通过 MCP 按授权读取技能，脚本另需显式授权、标准访问、逐次审批和通过验收的隔离沙箱。命令联网与平台网页工具分别控制。

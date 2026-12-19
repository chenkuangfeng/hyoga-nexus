# 部署配置

在仓库根目录将 `nexus.example.toml` 复制为 `nexus.toml`，填写 `[database].url` 及其他需要的段落。真实文件已被 Git 忽略，不提交凭据。API、worker 与 Alembic 启动时自动读取该路径；所有部署配置只来自此文件，环境变量与 `.env` 不再生效。修改后重启服务生效。

```toml
[database]
url = "postgresql+psycopg://nexus:CHANGE_ME@127.0.0.1:5432/nexus"
```

从仓库根目录执行 `uv run python -m nexus_worker`、`uv run uvicorn nexus_api.main:app --reload` 或 `uv run alembic -c alembic.ini upgrade head`。worker 可用 `--role run|background|all` 选择只跑 Run、只跑统一后台作业或两者。PowerShell 和 Bash 共用相同 TOML 格式。部署工作目录决定配置位置，相对 SQLite 路径也相对于该目录；SQLite 仅用于隔离验证，不能代替 PostgreSQL 部署验收。

数据库配置优先级：调用者显式 URL > 文件 `[database].url`。文件缺失或没有数据库字段会报配置错误，不回退其他来源；非法 TOML、错误类型及空连接串同样报错。Alembic 编程调用可通过 `Config.attributes["database_url"]` 显式注入测试连接串；不再使用 `alembic.ini` 的数据库默认值。错误不包含连接串或原始配置片段。

文件分段：`[database]` 数据库，`[auth]` 认证与 Cookie，`[logging]` 日志级别，`[security]` 凭据加密主密钥，`[model_credentials]` 模型供应商密钥（同时作为白名单），`[model_network]` 私有地址白名单，`[wecom]` 企业微信登录，`[platform]`、`[model]` 与 `[model_connection_pool]` 运行限制（`[model].max_concurrency` 是模型 Profile 未单独设置时的默认并发上限，`0` 表示不设静态上限），`[watchdog]` Run 停滞检测（只报告，不取消），`[knowledge]` 知识库内置存储目录（原文件与内置 SQLite 向量库）、单次上传上限、GraphRAG 通用参数（`graph_language` 产物语言，支持 `Chinese` / `English`；`graph_concurrent_requests` 构建内部并发 `1-32`、`graph_batch_size` 抽取批次大小 `1-1000`、`graph_max_tokens` 单次抽取输出上限 `256-65536`、`graph_reasoning_effort` GraphRAG 专属思考强度，默认 `auto` 跟随模型 Profile）、`graph_build_timeout_seconds`（单个 GraphRAG 构建整体超时，`0` 表示不设整体超时，默认 `7200`）、`graph_model_timeout_seconds`（单次 GraphRAG 模型或 Embedding 请求超时，默认 `300`）、Wiki 通用参数（`wiki_max_tokens` 单次合成输出上限 `256-65536`、`wiki_reasoning_effort` Wiki 专属思考强度、`wiki_retry_on_output_exhaustion` 是否在输出耗尽后重试一次、`wiki_retry_reasoning_effort` 重试强度，只允许 `none` / `minimal`），以及 `allow_tenant_local_stores`（默认 `false`：企业不能自建以服务器路径为存储的 `sqlite` 向量库与 `local` 原文件存储，只适合单企业部署时打开；企业配置的外部向量库、存储与图存储地址须为公网地址，私有地址须列入 `[model_network].private_host_allowlist`），`[background]` Run 之外统一后台作业的各 lane 并发、租约、心跳与轮询，`[sandbox]` 沙箱（默认启用并预置 `docker` / `local`，`allow_local` 缺省为 `true`；运维用 `[sandbox.profiles.<名字>]` 定义 `local` / `docker` / `bwrap` 档位，`default_profile` 在未声明档位时缺省为 `docker`，智能体按名字选择档位；`local` 在 Worker 当前环境直接执行，可用于生产，由 `allow_local = true` 控制，不要求开发认证或隔离报告；隔离后端须运行 `uv run python -m nexus_worker --sandbox-check [--profile 名字]` 并通过隔离验收，沙箱工具组才会出现，且仍需在智能体里打开；旧的扁平键仍有效，等同一个名为 `default` 的档位），`[web]` 联网工具组（默认关闭；`web_search` 的后端与密钥、`web_fetch` 的大小与超时限制），`[skills]` 技能（`allow_local_scripts` 内置技能的本地执行声明门禁；`builtin_dir` 内置技能目录，缺省 `skills`），`[codex]` 外部 Codex `app-server` 运行时（默认关闭；配置 `enabled`、`codex_bin`、`auth_mode`、`codex_home`、`mcp_base_url`、`network_access` 与 `startup_timeout_seconds`）。用户模型与智能体配置仍保存在数据库中，不在此文件管理。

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

`[sandbox].workspace_root` 是 local 与隔离后端共用的工作区根，新部署默认 `data/workspaces`，相对于进程启动目录。显式配置优先；未配置且已有 `data/sandbox` 目录时继续使用旧目录，不自动迁移数据。API/Worker 应使用同一共享目录，生产建议显式配置绝对路径。

### Codex 登录与会话目录

使用平台模型时，Codex 直连 OpenAI Responses。Chat Completions 和 Anthropic Messages 由 Worker 自动转换，无需另配端口或修改供应商协议。启动检查命令和故障分类见 [Worker 自检](../apps/worker/README.md#codex-启动与中断自检)。

优先使用 `model_profile`。文件登录模式和 `auto` 的登录回退需要指定受控的 `codex_home`，其下必须有普通文件 `auth.json`。Worker 只临时复制该文件到会话独立目录，进程退出后清理，不写回登录刷新结果。源凭据失效时需重新登录，系统钥匙串模式不适用。异常断电遗留文件会阻止下次运行，应停用对应 Worker 后核对并安全清理。目录隔离不替代操作系统对不同用户的读取限制。

旧共享目录升级时先停止派发、排空任务并备份目录与绑定表。预演时按租户、会话和绑定线程逐个核对 rollout 归属与目标路径。只迁移已确认属于该会话的线程记录到独立目录的对应相对路径，保留原件，不复制配置、凭据或其他线程。先用测试会话验证续聊和分支。无法确认归属或恢复失败时停用该路由，保留原始数据和绑定供核对，禁止恢复共享运行目录。

### Codex 指令与技能

在现有 `[codex]` 中配置，API 与 Worker 应使用相同配置并一起重启。独立 CLI 未指定 `CODEX_HOME` 时一般使用 `~/.codex`。Nexus 总是为运行指定独立状态目录，`codex_home` 仅作为上述登录来源。

| 配置 | 缺省值 | 作用 |
| --- | --- | --- |
| `instruction_mode` | `"default"` | 保留 CLI 默认基础指令。`"minimal"` 仅在可用 `save_skill` 时提醒模型确认保存结果，其他情况基础指令为空。`"empty"` 始终将基础指令设为空。三者都保留平台开发者指令、协议、权限和工具定义。 |
| `strict_isolation` | `false` | 启用后全部署 Codex 仅接受已验证的 Linux CLI 0.167.2、0.178.0。目录检查失败、发现会话和项目根之外的技能或版本不支持会终止运行。 |
| `skill_write_tenants` | `[]` | 授权空间 UUID 字符串数组。非空须启用严格隔离。 |
| `native_shell_tenants` | `[]` | 明确允许完整终端的 Linux 试点空间，必须是上一项的子集，且 `network_access=false`。 |

新建 Native 智能体默认选择租户可用的基础工具。已保存的偏好优先，包括空选择。Codex 不预选平台工具。两个运行时的技能均在编辑器中选择。

`minimal` 和 `empty` 关闭 CLI 自动注入的权限说明、环境路径及协作模式说明，实际沙箱、审批和工具授权不变。首轮只输入 `hi`、`你好` 等简单问候时省略技能目录、知识库目录和常驻记忆，普通任务及后续轮次按原规则提供。历史轨迹不会重写。需要 CLI 自动提供工作目录、日期等信息时用 `default`。

新运行由 Worker 创建仅本次运行可访问的回环 MCP 服务 `nexus`。仅注册 `toolbox`，不依赖 `mcp_base_url`。旧运行恢复仍保留该地址。读取技能绑定 `load_skill`、`read_skill_file`，可选 `search_skills`。导入个人草稿需启用技能组、绑定 `manage_skill` 并配置 `skill_write_tenants`。用户在平台预览确认后发布。

完整终端实验需 Linux、bwrap、可用的 CLI 发行包、模型凭据、通过验收的非 local 档位、standard 交互运行、脚本开关和 `run_skill` 绑定。仅验证了 CLI 0.167.2、无第三方依赖的 Python 脚本。未验证的系统不得加入试点。它允许执行任意终端命令，不能代替逐脚本审批。带依赖清单的脚本暂不交付，未启用挂载时仅返回正文。关闭试点请先停新请求、等待在途运行结束，清空 `native_shell_tenants`，再重新启动 API 和 Worker。

回退时先暂停新请求并核对在途审批，移除相关智能体的创作绑定，再清空名单、恢复默认指令并重启。已有不兼容绑定会阻止启动。保留草稿、审计与历史版本。严格隔离仅约束 Codex 技能发现和已验证能力，仍需操作系统权限及沙箱隔离敏感文件。

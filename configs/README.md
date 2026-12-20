# 部署配置

在仓库根目录将 `nexus.example.toml` 复制为 `nexus.toml`，填写 `[database].url` 及其他需要的段落。真实文件已被 Git 忽略，不提交凭据。API、worker 与 Alembic 启动时自动读取该路径；所有部署配置只来自此文件，环境变量与 `.env` 不再生效。修改后重启服务生效。

```toml
[database]
url = "postgresql+psycopg://nexus:CHANGE_ME@127.0.0.1:5432/nexus"
```

从仓库根目录执行 `uv run python -m nexus_worker`、`uv run uvicorn nexus_api.main:app --reload` 或 `uv run alembic -c alembic.ini upgrade head`。worker 可用 `--role run|background|all` 选择只跑 Run、只跑统一后台作业或两者。PowerShell 和 Bash 共用相同 TOML 格式。部署工作目录决定配置位置，相对 SQLite 路径也相对于该目录；SQLite 仅用于隔离验证，不能代替 PostgreSQL 部署验收。

数据库配置优先级：调用者显式 URL > 文件 `[database].url`。文件缺失或没有数据库字段会报配置错误，不回退其他来源；非法 TOML、错误类型及空连接串同样报错。Alembic 编程调用可通过 `Config.attributes["database_url"]` 显式注入测试连接串；不再使用 `alembic.ini` 的数据库默认值。错误不包含连接串或原始配置片段。

文件分段：`[database]` 数据库，`[auth]` 认证与 Cookie，`[logging]` 日志级别，`[security]` 凭据加密主密钥，`[model_credentials]` 模型供应商密钥（同时作为白名单），`[model_network]` 私有地址白名单，`[wecom]` 企业微信登录，`[platform]`、`[model]` 与 `[model_connection_pool]` 运行限制（`[model].max_concurrency` 是模型 Profile 未单独设置时的默认并发上限，`0` 表示不设静态上限），`[watchdog]` Run 停滞检测（只报告，不取消），`[knowledge]` 知识库内置存储目录（原文件与内置 SQLite 向量库）、单次上传上限、GraphRAG 通用参数（`graph_language` 产物语言，支持 `Chinese` / `English`；`graph_concurrent_requests` 构建内部并发 `1-32`、`graph_batch_size` 抽取批次大小 `1-1000`、`graph_max_tokens` 单次抽取输出上限 `256-65536`、`graph_reasoning_effort` GraphRAG 专属思考强度，默认 `auto` 跟随模型 Profile）、`graph_build_timeout_seconds`（单个 GraphRAG 构建整体超时，`0` 表示不设整体超时，默认 `7200`）、`graph_model_timeout_seconds`（单次 GraphRAG 模型或 Embedding 请求超时，默认 `300`）、Wiki 通用参数（`wiki_max_tokens` 单次合成输出上限 `256-65536`、`wiki_reasoning_effort` Wiki 专属思考强度、`wiki_retry_on_output_exhaustion` 是否在输出耗尽后重试一次、`wiki_retry_reasoning_effort` 重试强度，只允许 `none` / `minimal`），以及 `allow_tenant_local_stores`（默认 `false`：企业不能自建以服务器路径为存储的 `sqlite` 向量库与 `local` 原文件存储，只适合单企业部署时打开；企业配置的外部向量库、存储与图存储地址须为公网地址，私有地址须列入 `[model_network].private_host_allowlist`），`[background]` Run 之外统一后台作业的各 lane 并发、租约、心跳与轮询，`[sandbox]` 沙箱（默认启用并预置 `docker` / `local`，`allow_local` 缺省为 `true`；运维用 `[sandbox.profiles.<名字>]` 定义 `local` / `docker` / `bwrap` 档位，`default_profile` 在未声明档位时缺省为 `docker`，智能体按名字选择档位；`local` 在 Worker 当前环境直接执行，可用于生产，由 `allow_local = true` 控制，不要求开发认证或隔离报告；隔离后端须运行 `uv run python -m nexus_worker --sandbox-check [--profile 名字]` 并通过隔离验收，沙箱工具组才会出现，且仍需在智能体里打开；旧的扁平键仍有效，等同一个名为 `default` 的档位），`[web]` 联网工具组（默认关闭；`web_search` 的后端与密钥、`web_fetch` 的大小与超时限制），`[skills]` 技能（`allow_local_scripts` 内置技能的本地执行声明门禁；`builtin_dir` 内置技能目录，缺省 `skills`），`[codex]` 外部 Codex `app-server` 运行时（默认关闭；配置 `enabled`、`codex_bin`、`auth_mode`、`codex_home`、`network_access`、`startup_timeout_seconds`、`strict_isolation` 与租户试点名单；模式属于智能体配置）。用户模型与智能体配置仍保存在数据库中，不在此文件管理。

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

优先使用 `model_profile`。文件登录模式和 `auto` 的登录回退需要指定受控的 `codex_home`，其下必须有普通文件 `auth.json`。Worker 以临时文件加 `rename` 原子替换为每个用户级状态目录中的 `auth.json` 并常驻，并发 Run 不互相删除；不写回登录刷新结果。源凭据失效时需重新登录，系统钥匙串模式不适用。平台模型模式只经环境变量传密钥，会移除该目录中残留的登录文件。目录隔离不替代操作系统对不同用户的读取限制。

升级到用户级状态目录前先停止派发并排空 Codex 在途 Run，执行数据库迁移后再启动应用。迁移把已有智能体版本写为 `original` 或 `custom`，并把残留的旧协议 Run 以 `runtime_unavailable` 终止、不重放。旧会话级目录不迁移，由 `codex.cleanup` 后台任务删除；对应会话在下一轮按授权历史种子新建线程。无法确认线程归属或恢复失败时停用该路由，保留原始数据和绑定供核对。

### Codex 模式与技能

在现有 `[codex]` 中配置，API 与 Worker 应使用相同配置并一起重启。Codex 模式属于智能体配置：新建默认 `original`，自定义业务助手选择 `custom`。部署级不再接受 `instruction_mode`，出现时配置校验失败并要求删除。Nexus 为每个用户指定共享状态目录，`codex_home` 仅作为文件登录来源。CLI 版本只校验最低协议门槛（`>= 0.125.0`）并用于诊断；自定义提示词、技能隔离和 `steer` 等版本相关能力由运维在 `[codex]` 中按所装版本实测后声明，未声明即拒绝。

| 配置 | 缺省值 | 作用 |
| --- | --- | --- |
| `custom_mode` | `false` | 允许智能体使用自定义提示词模式。开启前须确认该 CLI 的提示词抑制与 AGENTS.md 屏蔽有效；开启时 `prompt_profile` 必填。 |
| `prompt_profile` | `""` | 自定义模式的工具说明档案，对应适配器 `resources/tool_guidelines-<profile>.json`。 |
| `isolated_skills` | `false` | 声明该 CLI 已通过技能隔离与动态工具回环验收。 |
| `steer` | `false` | 声明该 CLI 已验证运行中追加指令 `turn/steer`。 |
| `strict_isolation` | `false` | 启用后全部署 Codex 在启动线程前复查技能目录；目录检查失败或发现越界技能会终止运行。需同时声明 `isolated_skills = true`。 |
| `skill_write_tenants` | `[]` | 授权空间 UUID 字符串数组。非空须启用严格隔离。 |
| `native_shell_tenants` | `[]` | 明确允许完整终端的 Linux 试点空间，必须是上一项的子集，且 `network_access=false`。 |
| `network_access` | `false` | 命令联网权限上限。两种模式均可单独禁用。 |
| `startup_timeout_seconds` | `15` | CLI 握手、线程准备和 Turn 提交的启动超时，`1–120` 秒。 |
| `[codex.features]` | 平台默认三项 | 传给 `codex app-server` 的 `features.<名字>=<布尔>` 加固开关。整段替换平台默认值；0.178.0 起不认识的键会拒绝启动。 |

升级或更换 CLI 时：按 `codex features list` 调整 `[codex.features]` 的键名，运行 `uv run python -m nexus_worker.codex_check` 验证启动参数与握手，再打开 `custom_mode` / `isolated_skills` / `steer`。未配置 `[codex.features]` 时使用 `skip_host_skill_discovery=true`、`skill_mcp_dependency_install=false`、`memories=false`。

两种 Codex 模式均可在智能体表单调整启动超时、开启严格隔离或禁止命令联网。未设置的限制继承部署，不能放宽部署安全策略。

新建 Native 智能体默认选择租户可用的基础工具。已保存的偏好优先，包括空选择。Codex 不预选平台工具。原生模式隐藏并剔除系统提示词、工具、技能和知识库绑定；自定义模式在编辑器中保留这些字段，预填只含身份、目标与回复风格的短模板，发布时要求非空提示词。

新运行由 Worker 创建仅本次运行可访问的回环 MCP 服务 `nexus`。仅注册 `toolbox`；存在要求平台沙箱的已绑定技能时另注册独立的 `run_skill`。`toolbox` 按本轮授权动态列出已开放工具的紧凑参数签名与用途，数据面只允许 search、load 和 call。读取技能绑定 `load_skill`、`read_skill_file`，可选 `search_skills`。导入个人草稿需启用技能组、绑定 `manage_skill` 并配置 `skill_write_tenants`。用户可以预发布确认。`toolbox.call` 不转发脚本或任意命令。

完整终端实验需 Linux、bwrap、可用的 CLI 发行包、模型凭据、通过验收的非 local 档位、standard 交互运行、脚本开关和 `run_skill` 绑定。仅验证了 CLI 0.167.2、无第三方依赖的 Python 脚本。未验证的系统不得加入试点。它允许执行任意终端命令，不能代替逐脚本审批。带依赖清单的脚本暂不交付，未启用挂载时仅返回正文。关闭试点请先停新请求、等待在途运行结束，清空 `native_shell_tenants`，再重新启动 API 和 Worker。

回退时先暂停新请求并核对在途审批，移除相关智能体的创作绑定。迁移回退会把 `custom` 写回 `instruction_mode="empty"`、`original` 写回 `"default"`；已有不兼容绑定会阻止启动。保留草稿、审计与历史版本。严格隔离仅约束 Codex 技能发现和已验证能力，仍需操作系统权限及沙箱隔离敏感文件。

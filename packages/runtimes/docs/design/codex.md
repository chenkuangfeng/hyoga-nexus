# Codex 协议、上下文与模型轨迹

## Codex `app-server` 运行时适配器

经核对官方 Python 包与 `codex-cli` 的 `app-server` JSON-RPC 2.0 协议，高层封装未完整暴露反向审批请求、提权拦截、细粒度 `item/*` 通知及 `-32001` 过载退避所需的底层双向通道。按总体架构第 2.3 节前提，`adapters/codex/` 直接封装 `codex app-server --listen stdio://` 换行分隔双向 JSON-RPC 2.0 协议，并实现 `AgentRuntime` 端口：

- **三态能力矩阵（`capabilities/`、`adapters/codex/probe.py`）**：`RuntimeCapabilityMatrix` 维护 12 项能力的 `supported | unsupported | unverified` 状态。`probe_codex_cli_sync` / `probe_codex_runtime` 执行 `--version`（门槛 `>= 0.125.0`）与一次性 `initialize` 握手探测；可用时 `text_stream`、`approvals`、`cancel`、`conversation_resume`、`native_shell`、`native_file_write`（及配置了 MCP 桥时的 `tool_bridge` / `mcp` / `skills`）为 `supported`，`network_control` 为 `unverified`，离线 `execution_resume` 保持 `unsupported`。`steer`、自定义提示词和技能隔离不按版本推断，由部署在 `[codex]` 的 `steer` / `custom_mode` / `isolated_skills` 中声明；版本文本只用于最低门槛和诊断。
- **协议客户端与进程隔离（`adapters/codex/client.py`）**：`AsyncCodexAppServerClient` 以 `start_new_session=True` 派生独立进程组，仅透传最小系统环境白名单与显式 `CODEX_HOME` / 临时凭据变量；并发分流客户端请求响应、服务端通知队列与服务端反向审批请求；对 `-32001` 过载错误执行指数退避 + Jitter 重试，共用请求截止时间。线程管理和过载重试不计入模型尝试；关闭时按 `stdin EOF -> SIGTERM -> SIGKILL` 回收进程组，并对 stderr 尾部执行 Bearer / `sk-` / `nxr_` 与注入密钥脱敏。
- **协议断开**：等待 RPC 时断流与事件流 EOF 共用诊断。客户端在主动终止前最多等待 250 ms 收集自然退出状态与 stderr 分类，未知原因不猜测。仅保留阶段、可用的退出码和配置、权限、磁盘空间、协议行过长等固定分类。Windows 优先解析 npm 包内或提升到同级的原生可执行文件，避免批处理转义破坏 TOML 参数。
- **会话线程生命周期与事件投影（`adapters/codex/adapter.py`、`projector.py`）**：启动子进程前先通过 `CodexSessionBindingPort.load()` 核验用户级 `CODEX_HOME` 中的线程绑定与授权；按绑定状态依次执行 `thread/fork`（同一用户目录直接派生）、`thread/resume`（同会话续聊，只有明确缺失才重建，成功替换后发出 `runtime.thread_restarted`）或 `thread/start`（新会话及回退/截断分支在首轮用户输入中附上授权历史种子）。流式通知映射为 `reasoning.delta/completed`、`message.delta/completed`、`tool.started/progress/completed/failed`、`usage.updated` 及 Turn 级 `RunTrajectoryRecord`；`turn/completed` 的 `completed / interrupted / failed` 与子进程异常退出分别收敛至平台统一终态。
- **在线审批桥与活跃计时暂停（`adapters/codex/approvals.py`）**：拦截 `item/commandExecution/requestApproval` 与 `item/fileChange/requestApproval`；命令先经参数守卫扫描（`CRITICAL` 直接回复 `decline` 并记录 `tool.guard_finding`，`HIGH` 强制人工审批且不可会话记住），再按 `tool_access`（`read_only` 拒绝写操作、`standard` / `strict` 走审批）复核平台 `ActionGrant` 或挂起等待用户决策。等待人工审批期间 `_ActiveClock` 暂停累计 `max_seconds` 活跃预算；向 Codex 始终只回复单次 `accept` 或 `decline`（不发送 `acceptForSession`），由平台逐次查库保证撤销会话授权立即生效。对 `item/permissions/requestApproval`，仅当标准交互任务的部署允许联网时转发单独的联网请求，确认后仅授予本轮。额外目录、混合权限与未知范围均拒绝。
- **用量投影（`adapters/codex/usage.py`）**：新建线程以零为基线，恢复与分支使用 Turn 开始前同线程旧 Turn 的累计通知。按累计差值更新输入、缓存、输出、推理及总量，同一累计值去重。提交 Turn 记一次尝试，后续用量增量反映额外调用。缺基线或计数回退时保留已确认下界并发出 `runtime.usage_incomplete`，存在累计 Token 上限时中断。旧协议只有 last 时仅兼容单次取值，无法精确区分多次等量调用。流式通知到达前无法预防超额。
- **流式缓冲（`adapters/codex/buffer.py`）**：RPC 响应直接完成等待任务，通知和审批按接收顺序消费。文本、推理、工具增量仅合并尚未消费且非文本参数完全相同的相邻批次，合并窗口分别为 40、80、150 毫秒，单批合并上限为 64 KiB 原始行字节。首字无主动等待。默认容纳 2048 批或 32 MiB 原始行，另为控制消息保留 32 批和 1 MiB。超限触发 `codex_buffer_overflow` 中断。轨迹记录缓冲字节、批次数高水位和合并数，这些指标不代表进程 RSS。

#### Codex 上下文投影

客户定制已写入基础指令的记忆、技能索引和知识库目录不重复投射为用户消息。其他参考资料独立保留，最后一项为真实请求。新线程按完整轮次补齐授权历史，续聊沿用 CLI 状态。

Codex 的 contextCompaction 项按 ID 写入独立的 context_compaction 轨迹和共享开始、结束事件。重复通知去重，结束前缺少完成通知按中断关闭。该操作不触发 Native 摘要生成，也不写入平台摘要链。压缩前后 Token 数缺失时留空。model.completed 与响应快照的 context_input_tokens 取最后一次模型调用报告的输入数量，包含缓存。未收到报告或压缩后尚无新报告时为空。

Codex 带用量通知的进度检查点包含已确认调用次数、线程累计值、当前 Turn 已知消耗和不完整标志。平台在同一事务保存进度与用量事件，响应轨迹保存最终检查点。恢复时迟到的较小旧基线不会覆盖新位置。压缩后计数回退、混合通知无法去重、字段不合法或完成时完全缺报均按不完整处理。无法确认用量时消耗字段为空，强制累计预算下终止执行。检查点用于核对计量，不允许重放执行中的 Turn。

### Codex 平台模型协议转换

使用平台凭据时，Responses 仍走 CLI 直连。Chat Completions 和 Anthropic Messages 由 Worker 创建 Native 模型适配器，使用相同的模型地址策略、参数、凭据租约和错误分类。`adapters/codex/bridge.py` 为单个 Run 绑定 IPv4 回环随机端口，CLI 只获得一次运行有效的随机 Bearer 令牌。每次请求复核上下文授权，不接受客户端选择的供应商、模型或预算。监听器不提供工具执行接口。断开请求取消上游流，退出时关闭监听和模型客户端。

仅转换完整文本历史、函数调用、文本自定义工具、可展示的推理摘要与用量。工具结果按 call_id 回填，工具执行与审批由既有 Codex 链路处理。用量经 response.completed 返回 CLI，平台只按原有线程计量路径入账。请求体上限 16 MiB，不支持图片输入、previous_response_id、服务端压缩或供应商托管搜索，未转换的工具类型不向上游声明。模型仍需支持对应协议的工具调用。上游鉴权失败、网络策略拒绝及截断不会切换供应商。

### Codex 模型调用轨迹

转换桥在授权后按请求写入转换后的消息、工具定义和自定义工具标记。每个请求保留完整回复、结构化调用、单次用量和从运行已有用量起算的累计值。完成记录后才发送 SSE 完成事件，避免下一次调用与写入竞争。失败和断开保留已接收的部分输出。适配器仅在已准备请求、尚无桥接记录且运行失败或中断时补写失败记录。

Responses 直连和文件登录按 Turn 写入平台可见的基础指令、实际下发的历史种子、参考数据和当前输入。回复按顺序合并阶段消息与最终文本，工具调用沿用平台调用标识。恢复线程时由 CLI 管理的历史和内部提示不可见。完整正文位于 `text`，兼容字段 `content` 最多保留 4000 字符。轨迹沿用平台来源授权复核。

### Codex 指令与两种模式

线程准备共用基础指令参数，策略变化时冷启动。仅提示词（角色、语言、知识库名称）变化时，在支持的 CLI 上以 `thread/resume` 携带新的 `baseInstructions` 沿用线程。严格模式核验技能路径并拒绝授权根外技能与链接逃逸。两种模式按授权通过 Worker 的 `nexus` 服务注册单个 `toolbox`，仅在存在要求平台沙箱的已绑定技能时额外注册 `run_skill`。Chat Completions 与 Anthropic Messages 接收 `mcp__nexus__toolbox` / `mcp__nexus__run_skill`。

默认模式省略 `baseInstructions` 与 `developerInstructions`、不预载平台资料，完整保留 Codex 官方原生工具与 Skill 机制（在多用户目录隔离边界内向当前用户开放个人 `runtime/.codex/skills` 与工作区 `.agents/skills` 读写）。客户定制仅传 `baseInstructions`、省略 `developerInstructions`，与 Native 共用 `nexus_core.runtime.prompts` 核心行为、表达、参考隔离、知识库 `[ID:n]` 引用与记忆模块（只要存在常驻、外部快照或动态召回记忆即注入 `## Reference information` 与 `## Memory`，常驻记忆直接输出无额外围栏的纯列表，记忆草稿提交与 Native 一致免审批），并融合 Codex 原生非编程通用原则；工具与 Skill 机制保持与默认模式和 Codex 官方一致，不预载平台 `skills:catalog`，两种模式均通过 `toolbox` 按需读取已绑定平台技能。按静态规则 → 角色 → 表达与进度 → 参考边界 → 工作规则与工作区（含权限模式）→ 平台资源与知识库目录 → 记忆沉底的顺序组装，保护前缀缓存；每轮动态召回 `memory:recall` 随当轮输入附带。参考块采用 `<reference_data>` 轻量围栏与指令分离，去掉默认程序员身份、Git 及编码规范，不维护版本化原生工具指南。

权限仍由 `tool_access`、沙箱配置、`network_access` 与 `strict_isolation` 组合决定，不另设 Codex 权限模式。命名权限档位同时只读放行 CLI 实际可执行文件及同目录辅助程序；只列工作区时，安装在用户主目录的 CLI 无法在沙箱内重建命令进程。0.179 起的 `plan` 属于 collaboration mode，需要实验性 `experimentalApi` 能力和 `thread/settings/update`，0.163/0.178 不支持；`auto` 模型也没有稳定的 app-server 配置入口。智能体配置继续显式传递模型档案。

基础指令被覆盖时，`project_input` 在预算计算前检查首轮独立问候，仅对明确的问候词按宿主键省略目录。角色、插件贡献和用户原文保持不变，转换桥不按文本内容删除消息。

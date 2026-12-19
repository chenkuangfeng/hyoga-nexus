# Codex 运行时适配器

> **待确认的 4.5g**。新协议以本文末尾 4.5g 和对应规格为准。此前的只读工具列表、关闭原生发现、动态创作与脚本回调描述仅适用于旧协议和在途运行。
路线图第 4 步要求接入 OpenAI Codex 作为平台的首个外部编程智能体运行时（`runtime_type = "codex"`），使其与 Native 引擎共用统一的 `AgentRuntime` 契约、授权体系、会话存储、实时事件总线、审批与产物收集。

经核对官方 `openai-codex` Python SDK 与 `codex-cli 0.167.2` 的 `app-server` JSON-RPC 2.0 协议 Schema：官方高层 SDK 底层同样派生 `codex app-server --listen stdio://` 子进程，但未向宿主完整暴露服务端反向审批请求（`item/*/requestApproval`）、提权拦截（`item/permissions/requestApproval`）、细粒度 `item/*` 事件投影及 `-32001` 过载退避所需的底层接缝。按架构文档第 2.3 节的通道前提规则，本变更采用直连 `codex app-server`（stdio 换行分隔双向 JSON-RPC 2.0）方案，配合 CLI 版本门槛探测（`>= 0.125.0`）与进程树隔离回收。

本次实施打通从三态运行时能力声明、异步 `app-server` 协议客户端、会话绑定（`thread/start` / `thread/resume` / `thread/fork`）、流式事件与消息/轨迹双写投影、在线驻留审批桥（复用 `ActionApprovalRecord` 与 `ActionGrantRecord` 且保证撤权即时生效）、`turn/interrupt` 协作取消、Run 作用域临时 MCP 只读工具桥，到 Worker 运行时路由与前端智能体编辑器的完整本地闭环，并提供假 `app-server` 协议夹具与 Native/Codex 共用运行时契约测试集。真实 Codex 账号在线验收留在路线图第 7.2 节门禁处执行。

## 范围

- **通道门禁与能力探测（4.1）**：记录通道核对结论；实现 `codex` CLI 版本门槛（`>= 0.125.0`）与 `initialize` 握手探测；提供三态能力矩阵（`supported | unsupported | unverified`），`network_control` 与 `steer` 按架构约束标记为 `unverified` / `unsupported`。
- **部署配置与环境隔离**：在 `configs/nexus.toml` 新增可选 `[codex]` 配置段（`enabled`、`codex_bin`、`auth_mode`、`codex_home`、`mcp_base_url`、`network_access`、`startup_timeout_seconds`）；子进程采用最小白名单环境变量启动，剥离平台数据库与加密主密钥，退出时递归回收进程组。
- **会话映射与分支（4.2）**：基于现有 `runtime_session_bindings` 维护平台 `session_id` 与 Codex `thread_id` 映射及会话外独立 `CODEX_HOME`；支持首次或跨 Runtime 历史种子 `thread/start`、多轮 `thread/resume`（线程失效或无法安全同步时可受控重建）及完整会话分支 `thread/fork`。
- **事件、消息与轨迹投影（4.3）**：将 `item/agentMessage/delta`、`item/reasoning/*Delta`、`item/started`、`item/completed`、`thread/tokenUsage/updated`、`turn/completed` 映射为平台标准 `RunEvent`、`MessageRecord`、`ToolInvocationRecord` 与 Turn 级 `RunTrajectoryRecord`，兼容现有对话流、轨迹检查器与产物登记。
- **在线驻留审批桥（4.4）**：拦截命令执行与文件变更审批，结合智能体 `tool_access` 与参数守卫（`CRITICAL` 硬拒绝、`HIGH` 必审）；支持在线挂起唤醒与会话级 `ActionGrant` 自动放行，始终对 Codex 回复单次 `accept` / `decline` 以确保平台撤权下一次调用立即生效；拒绝沙箱提权请求。
- **取消与中断（4.5）**：响应平台取消令牌与心跳取消信号，发送 `turn/interrupt` 并对齐用户取消（`cancelled`）与异常/系统中断（`interrupted`）终态。
- **Run 作用域平台 MCP 工具桥（4.6）**：在不新增数据库表的前提下，复用 `/mcp/{id}` 无状态只读工具面，签发绑定当前 Run 主体、租户、知识库范围与启用只读工具白名单的临时 Bearer 令牌，Run 结束即失效。
- **平台校验、Worker 路由与智能体界面**：放开 `agents` 服务对 `codex` 运行时的配置校验（拦截不兼容的仅 Native 内部工具或需 `unverified` 能力的技能）；Worker 按 `runtime_type` 路由执行；智能体编辑器支持选择 `Native` / `Codex` 运行时并保持表单读写一致。

## 非目标

- 不在本变更内实现第 5 步的 Claude Code 适配器。
- 不启用实验性的 `codex app-server` WebSocket 远程传输，未验证前保持 `turn/steer` 关闭。
- 不向多用户开放 `full-access` 沙箱模式；不通过无状态 MCP 端点暴露仅限 Native 进程内循环的有状态写工具（如 `todo`、`delegate_task`、`schedule_manage`、`save_skill`）。
- 在用户提供真实 Codex 账号/模型完成在线验证前，不宣称线上门禁已通过，亦不提前归档本提案。

## 后续优化范围（计划）

在现有适配器内推进，保留 stdio、平台统一契约与 Codex 自主管理的执行循环。首批解决只读策略、共享目录、用量核算与异常恢复风险。随后改善高负载流式输出、上下文恢复与可见性，交付用户追问、追加指令、文件审阅和受控撤销。按职责逐步拆分代码，最后依据测量结果决定是否启用进程复用。

[实施清单](tasks.md#后续实施计划)划分交付批次，[设计](design.md#后续优化设计)记录依赖和回退条件。当前实现状态仍以路线图已勾选项目为准。实际扣费、替换其他 Runtime、任意宿主目录恢复和中断任务自动重放均不在范围内。

## 4.12 统一上下文引擎（计划）

将 Native 已验证的通用规划、预算、历史分组与压缩恢复能力逐步迁入 `packages/context`。同一会话在授权允许时可以切换 Native 和 Codex，切回后能接续期间的任务与证据。工作台统一展示来源、窗口占用、压缩与同步状态。复用现有 Core 契约，保持 Native 原有预算、恢复与工具行为，未来其他适配器可以接入。

统一的是处理逻辑和会话历史语义。每次 Run 单独生成快照，多个智能体不共享可变执行状态、凭据或未授权历史。接入 Claude Code、跨会话自动共享记忆、将知识库全文默认注入均不在范围内。新增行为见[统一上下文规格](specs/unified-runtime-context/spec.md)，沿用现有 context-continuity 与 run-context-budget 的约束。

### 4.5a 协议兼容性与异常退出诊断

覆盖使用平台模型时在 initialize 前关闭的故障。Worker 明确模型协议要求，工作台给出修复路径，保留可公开的退出状态。为部署人员提供可选的本机自检，不发起模型请求、不修改绑定或重试原 Run。

### 4.5b 平台模型协议转换
让 Codex 使用已绑定的 Chat Completions 和 Anthropic Messages 模型。Responses 直连保留，替代 4.5a 的不兼容拒绝路径。

### 4.5c 轨迹请求、响应与工具快照补齐
消除 Codex 轨迹记录中的指令字数占位符与响应/工具字段缺省：通过本地转换桥执行时按每次真实模型请求保存完整消息历史、工具定义、返回文本、工具调用与分次用量；Responses 直连或文件登录时完整保存平台注入的指令、历史种子、参考数据块、可用工具定义及本轮完整回复与工具调用。

### 4.5d 智能体编辑器兼容性提示
个人与企业编辑器切换到 Codex 后保留全部工具、技能入口与卡片，禁用不兼容选项并解释原因，保存前明确处理已有冲突。

### 4.5e 统一技能服务和 Codex 指令管理

让同一智能体使用 Native 或 Codex 时都能读取获授权的同一技能版本，并有选择地开放个人技能创作。企业技能仍需走现有分享和审核流程。保留当前只读 MCP 端点的权限边界，不开放任意脚本执行、不自动导入宿主技能、不将个人登录目录作为共享运行目录。实施顺序、试验依据和退出条件见 [设计 4.5e](design.md#codex-skill-plan)。

4.5e 补充范围包括精简 CLI 附加说明，减少首轮纯问候携带的资料，保持权限和智能体角色。

取消部署级工具与技能预选，保留 Native 用户工具偏好和智能体显式绑定。

旧版 4.5f 使用 Worker 反向调用执行脚本，保留为迁移基线。

### 4.5g 保留原生能力，通过一个 Nexus MCP 工具按需加载平台技能

**等待评审，尚未实施。** 目标是让 Codex 使用自己的文件访问和 Shell 完成平台技能任务。Nexus 负责发现、授权、版本、依赖、只读目录投射及业务服务。与 [Native 清单](../2026-12-18-native-public-tools-and-skills/proposal.md) 共享技能内容，不套用 Native 的工具数量限制。

| 用户可见行为 | 建议确认的方案 |
| --- | --- |
| Codex 原生能力 | 保留当前 CLI、模型及策略允许的全部原生工具、技能发现、创建、安装、插件和子智能体能力。使用隔离的用户与项目来源，禁止继承服务器个人目录 |
| Nexus 增量 | 有平台授权时注册一个 MCP Server `nexus`，仅提供一个工具 `toolbox`，动作限定为 search、load、call。无平台能力时不注册。其他原生或独立第三方 MCP 不计入 |
| 搜索与使用 | 按需搜索知识库、记忆、历史、定时任务、跨智能体委派及已注册的观澜能力。只返回授权元数据，按业务操作独立审批 |
| 加载与执行 | load 准备当前 Run 的只读技能目录和匹配的解释器，返回沙箱路径。Codex 自行读 SKILL.md、附件及执行脚本。没有 MCP read、run 或隐藏的脚本执行代理 |
| 创建与导入 | 原生 skill-creator 可在工作区创建技能。用户明确要求时通过 call 的 skill.import 导入为个人草稿，平台预览确认后才能发布 |
| 权限选择 | 建议延续现有权限，完整终端仅对明确授权的隔离环境开放。需要逐脚本强制限制但环境无法保证时，关闭执行并显示原因 |

本次不开放长期只读 MCP 写入，不复制全库，不代替金融数据源或实现规划中的金融工具。旧 Run 保持旧协议，新 Run 不同时注册两套工具。详见[设计](design.md)、[规格](specs/codex-runtime-adapter/spec.md)及[任务](tasks.md)的 4.5g 部分。

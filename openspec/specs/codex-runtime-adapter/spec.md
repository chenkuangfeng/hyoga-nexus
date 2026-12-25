# Codex 运行时适配器

## Purpose

以下为能力契约。实际可用性以部署探测和授权为准，未验证能力不得开放。待实现与待验收范围见[路线图第 7.2 节](../../../docs/roadmap.md)。跨运行时历史同步见[统一上下文](../unified-runtime-context/spec.md)。

## Requirements

### Requirement: Codex App-Server Capability Probing and Gating
系统 MUST 支持探测 `codex` CLI 版本与 `app-server` `initialize` 协议能力，并以 `supported | unsupported | unverified` 三态能力矩阵对外报告 Codex 运行时能力；当部署未启用 `[codex].enabled`、CLI 缺失或版本低于 `0.125.0` 时，系统 MUST 拒绝执行 Codex Run 并返回稳定错误码，且不得将未验证的 `network_control` 能力报告为 `supported`。

#### Scenario: CLI 版本满足门槛且握手成功
- **WHEN** `codex --version` 返回 `>= 0.125.0` 且 `app-server` 完成 `initialize` / `initialized` 握手
- **THEN** 能力探测器返回 `text_stream`、`approvals`、`cancel`、`conversation_resume`、`native_shell`、`native_file_write` 为 `supported`，`execution_resume` 为 `unsupported`，`steer` 仅在独立验证通过后开放，`network_control` 为 `unverified`

#### Scenario: CLI 缺失或版本过低
- **WHEN** `codex` 二进制不存在或版本低于 `0.125.0`
- **THEN** 能力探测器将执行能力标记为 `unsupported`，运行该智能体时以稳定错误码 `runtime_unavailable` 失败


### Requirement: Agent Resource Compatibility Validation for Codex Runtime
平台在发布 Codex 智能体时 MUST 校验模式、平台绑定、技能和运行时兼容性。两种提示词模式均允许平台绑定，拒绝仅限 Native 内部循环或依赖未验证能力的绑定，按实际动作授权。

#### Scenario: Codex 默认模式发布保留平台绑定
- **WHEN** 用户以 Codex 默认模式发布曾在平台定制模式下编辑过的智能体
- **THEN** 仅清除角色提示词，保留工具、技能和知识库绑定，按授权启动 Run 级 MCP

#### Scenario: 绑定知识库与只读检索工具的平台定制智能体保存成功
- **WHEN** 用户创建平台定制模式的 Codex 智能体并绑定知识库与 `search_knowledge`、`read_document` 工具
- **THEN** 平台校验通过并持久化智能体配置

#### Scenario: 绑定仅 Native 内部工具被拒绝
- **WHEN** 用户为 Codex 智能体绑定 `delegate_task`、`todo` 或 `schedule_manage`
- **THEN** 平台拒绝保存并返回 422 配置错误，说明该工具不支持 Codex 运行时

#### Scenario: 平台模型协议转换
- **WHEN** Codex 选用平台模型凭据，自定义模型地址明确配置 Chat Completions 或 Anthropic Messages
- **THEN** Worker MUST 使用按 Run 隔离的 Responses 转换服务复用 Native 模型，真实密钥不得交给 CLI，工具由原审批链执行，保留 Responses 直连和文件登录

#### Scenario: 协议意外关闭
- **WHEN** 子进程在握手、线程准备、提交或执行 Turn 时断开
- **THEN** 系统必须保留中断阶段与可获得的原始退出码，不重发，不公开 stderr、密钥或地址；本机诊断可独立验证握手和查询当前模型协议


### Requirement: Session Thread Mapping, Resume and Fork
平台 MUST 在 `runtime_session_bindings` 中维护 `session_id` 与 Codex `thread_id` 的映射，并在会话可写目录之外按 `(tenant_id, principal_id)` 隔离用户级 `CODEX_HOME`。线程归属以绑定为准，Worker 只恢复或分支本会话绑定或已授权来源的线程。新会话首次运行使用 `thread/start`；续聊使用 `thread/resume`（确认线程失效或无法安全同步时按授权检查结果拒绝或回退为携带已授权历史上下文种子的 `thread/start`）；完整会话分支在首次运行时直接通过 `thread/fork` 派生独立线程，消息截断分支从平台截断后的已授权历史启动新线程。

#### Scenario: 同一会话多轮对话恢复已有线程
- **WHEN** 已绑定 `thread_id` 的 Codex 会话提交第二轮用户消息，原线程授权与同步状态均有效
- **THEN** 适配器复用已验证的活跃线程或调用 `thread/resume` 恢复原 `thread_id` 并执行新 Turn，不丢失上一轮线程上下文

#### Scenario: 完整会话分支触发 thread/fork
- **WHEN** 用户对已完成且源线程授权与同步状态有效的 Codex 会话执行完整分支并在新分支会话发起首轮运行
- **THEN** 适配器在同一用户级 `CODEX_HOME` 内基于源 `thread_id` 调用 `thread/fork`，不复制 rollout，将新 `thread_id` 绑定到分支会话，原会话线程不受影响

#### Scenario: 同一用户并发会话
- **WHEN** 同一用户的两个会话同时运行 Codex
- **THEN** 两者共享 `CODEX_HOME` 但写入各自线程，工作区和产物目录相互隔离，文件登录凭据以原子替换维护，任一 Run 结束不影响另一 Run

#### Scenario: 删除会话与移除成员
- **WHEN** 用户删除 Codex 会话，或成员被移出空间
- **THEN** 前者删除该会话绑定线程的 rollout，后者删除整个用户级 `CODEX_HOME`，其他用户与会话不受影响


### Requirement: Unified Event, Transcript, Trajectory and Terminal State Projection
Codex 适配器 MUST 将 `app-server` 的流式通知与终态映射为平台统一事件、消息历史、工具调用记录与轨迹快照，且子进程异常退出或流结束无终态时必须归为 `interrupted` 或 `failed`，不得静默当作成功完成。

#### Scenario: 流式文本、工具调用与用量投影
- **WHEN** Codex Turn 依次发出思考增量、命令/MCP 工具 `item/started` 与 `item/completed`、文本增量、`thread/tokenUsage/updated` 及 `turn/completed(status="completed")`
- **THEN** 平台持久化对应的 `reasoning.*`、`tool.started` / `tool.completed`、`message.completed`、`usage.updated` 与 `run.completed` 事件，同时在 `messages`、`tool_invocations` 和 `run_trajectory_records` 中写入完整配对记录

#### Scenario: 轨迹完整保存请求、工具定义与响应快照
- **WHEN** Codex Run 通过本地协议转换桥或直连模式执行并在轨迹检查器中被授权主体查看
- **THEN** 转换桥模式按每次真实模型请求保存完整 `messages`、`tools`、响应 `text`、`tool_calls` 与分次用量且不与 Turn 汇总重复计数；直连模式完整保存平台注入的指令、历史种子、参考数据、可用工具定义及本轮完整回复 `text` 与 `tool_calls`，不使用字数占位符替代系统指令

#### Scenario: 用户取消触发 turn/interrupt
- **WHEN** Codex Turn 运行中收到平台取消信号
- **THEN** 适配器向 `app-server` 发送 `turn/interrupt`，等待中断收尾并清理子进程组，Run 终态记录为 `cancelled`；若非用户取消而由进程退出或服务端中断结束，Run 终态记录为 `interrupted`


### Requirement: In-Flight Approval Bridge and Immediate Grant Revocation
Codex 适配器 MUST 将 `commandExecution` 与 `fileChange` 的审批请求桥接为平台 `ActionApprovalRecord` 与 `approval.requested` 事件，并在当前 Worker 持有租约期间在线等待用户审批或取消；会话级放行（`remember="session"`）MUST 完全由平台 `ActionGrantRecord` 逐次复核驱动，适配器不得向 Codex 发送 `acceptForSession` 以确保撤销授权在下一次调用立即生效；沙箱提权请求（`item/permissions/requestApproval`）MUST 一律拒绝。

#### Scenario: 命令审批批准与拒绝
- **WHEN** Codex 发起 `item/commandExecution/requestApproval`
- **THEN** Run 进入 `waiting_approval` 且发出 `approval.requested`；用户批准后 Worker 被唤醒并回复 `accept` 使 Turn 继续，用户拒绝后回复 `decline` 且工具记录标记为拒绝

#### Scenario: 会话级放行在撤销后立即失效
- **WHEN** 用户以 `remember="session"` 批准某类 Codex 操作，随后在会话中撤销该 `ActionGrant`，之后 Codex 再次请求同类操作审批
- **THEN** 撤销前的第二次同类请求由适配器查库自动回复 `accept` 并记录审计 `approval.grant_used`；撤销后的请求重新进入 `waiting_approval` 等待用户审批


### Requirement: Subprocess Isolation and Run-Scoped MCP Tool Bridge
Codex 子进程 MUST 净化环境，隔离不同用户的工作区、会话产物、原生技能来源与凭据，`CODEX_HOME` 不加入沙箱可写根。不向 CLI 挂载平台技能、依赖和草稿。平台 MCP 使用限定主体、资源和操作的临时令牌，终态立即失效，长期只读端点不得获得写权限。命名权限档位 MUST 只读放行实际存在的 CLI 可执行文件安装路径，使沙箱内的命令进程可以重新执行自身；不得因此放行整个用户主目录。

#### Scenario: 跨进程 MCP 临时令牌鉴权与终态失效
- **WHEN** Codex 持 Run 专属临时令牌通过 `toolbox` 调用知识库检索，并在终态后重试
- **THEN** 运行期间仅能检索当前 Run 用户有权访问且绑定在智能体范围内的知识库；Run 结束后的访问立即返回 `401 unauthorized`

#### Scenario: 只读自动化与共享认证来源
- **WHEN** 两个会话配置相同认证来源，其中一个只读任务未触发审批
- **THEN** 两者的工作区独立，只读任务无法写入工作区、产物目录与 `CODEX_HOME`，无法保证隔离时拒绝启动

#### Scenario: CLI 安装在用户主目录
- **WHEN** Codex CLI 安装在用户主目录并通过命名权限档位启动
- **THEN** 沙箱内命令可执行且工作区与当前会话输出仍按授权读写，只有 CLI 实际可执行路径获得只读访问


### Requirement: Safe Thread Recovery and Usage Accounting

恢复、计量和预算边界仍待联合验收。

适配器 MUST 保留可恢复绑定，区分线程累计、Run 增量、上下文占用和费用估算。

#### Scenario: 恢复失败
- **WHEN** 恢复发生临时异常、身份错误或新绑定保存失败
- **THEN** 旧绑定保持有效记录，错误可诊断，不重复提交有副作用的 Turn

#### Scenario: 多次用量通知
- **WHEN** 已知累计基线为 1000，同一周期依次收到 1100、1100、1350
- **THEN** 本 Run 新增 350，进度与轨迹一致，超出预算触发中断


### Requirement: Bounded Streaming and Context Recovery
适配器 MUST 限制流式缓冲，保留事件顺序与消息角色，并按能力报告上下文状态。

#### Scenario: 慢消费者与上下文重建
- **WHEN** 长会话重建后出现高频增量与压缩通知
- **THEN** 历史仅包含当前授权内容，工作台可识别重建和已知压缩状态，正常完成时最终消息完整，超限中断有明确原因


### Requirement: Interactive Turns and File Review

追问与文件审阅、撤销属于待交付目标。追加指令受当前 Turn 能力限制。

平台 MUST 独立校验追问、追加指令、文件读取与撤销权限。

#### Scenario: Codex 接收补充指令
- **WHEN** 已验证版本的当前 Run 发出 runtime.steer_ready，所属用户提交补充指令
- **THEN** Worker 在租约内记录投递尝试，携带 expectedTurnId 调用 turn/steer，仅在回执匹配时追加消息并发出 input.injected
- **AND** 回执超时、错配或未投递即终止时记录 input.failed，工作台可重放回执，未就绪时可发送普通下一轮

#### Scenario: 迟到的补充指令
- **WHEN** 目标 Turn 已结束或请求重复
- **THEN** 不会将指令发送给新 Turn，重复请求不产生第二次执行

#### Scenario: 用户回答追问
- **WHEN** 有权用户在等待时限内回答当前问题
- **THEN** 对应 Run 恢复执行一次，刷新页面可见处理结果

#### Scenario: 文件在执行后已被编辑
- **WHEN** 用户查看 Diff 后请求整轮撤销且任一目标文件已变更
- **THEN** 预检报告冲突且不覆盖任何文件


### Requirement: Conditional Process Reuse

进程复用为待验证实验，未通过隔离和性能验收前保持关闭。

Worker MUST 在复用前验证租约、授权与凭据隔离，默认按 Run 启动进程。

#### Scenario: 无法更新进程内的旧令牌
- **WHEN** 新 Run 无法安全替换前一轮 MCP 令牌
- **THEN** 旧令牌保持失效，Worker 使用新进程并隔离旧事件


### Requirement: 用量检查点一致性
平台 MUST 在同一事务保存当前 Turn 已知用量与对应进度事件，未知消耗不可作为零用量成功结算。

#### Scenario: 强制预算下缺少本轮计量
- **WHEN** Codex 完成通知前没有有效用量或累计计数出现无法确认的回退
- **THEN** 标记计量不完整，保留已确认的下界并停止后续执行，不覆盖已有用量或盲目重发请求


### Requirement: Codex 按运行授权共享平台技能
平台 MUST 复核运行、用户、智能体及版本，隔离长期端点。平台业务变更只经 `toolbox` 的 call 动作提交，由 Worker 逐次审批。原生本地创建不自动写入平台。

#### Scenario: 已绑定的技能被加载
- **WHEN** 任一提示词模式绑定可兼容技能并通过 `toolbox` 检索与加载
- **THEN** 按与 Native 相同的授权和版本选择只读提供正文和允许的资源，不在系统提示词中注入全量技能目录。同名来源互不覆盖，撤权后停止访问。

#### Scenario: 模型请求保存技能
- **WHEN** 获准的交互运行请求保存或回滚
- **THEN** 提交前复核内容和版本，拒绝或重复回调不得产生额外变更


### Requirement: 受控线程与能力展示
两种模式 MUST 由 Codex 执行和压缩，保留部署允许的原生能力。仅 Native 使用 Native 工具偏好。平台记录事件、审批、用量和实际限制，标明配置来源与观测边界。

#### Scenario: Codex 默认运行
- **WHEN** 用户发送普通请求
- **THEN** 不覆盖基础和开发者指令，按授权注册平台 MCP，不投射平台技能，允许 CLI 发现工作区内的 AGENTS.md，平台不放置全局 AGENTS.md。缺少平台 MCP 配置不阻塞启动。

#### Scenario: 平台定制运行的系统提示词
- **WHEN** 平台定制模式启动线程
- **THEN** baseInstructions 依次包含角色提示词、按本轮开放原生工具裁剪的工具说明、进展与语言等通用行为、可读知识库名称、用户工作区与本会话输出相对路径和简短权限说明。用户请求创建的文件默认写入共享工作区，会话输出目录只用于用户明确要求导出或下载的文件。自动化仅允许访问授权输出，提示词不得包含宿主绝对路径；不包含编码规范段落、常驻记忆、全量技能目录或 CLI 默认权限与环境长文，不写 developerInstructions

#### Scenario: 平台定制运行屏蔽 AGENTS.md
- **WHEN** 工作区多层目录存在 AGENTS.md、覆盖文件或备用文件
- **THEN** 不自动注入这些文件，不修改源文件；`CODEX_HOME` 存在全局指令文件或 CLI 版本未验证屏蔽效果时拒绝启动

#### Scenario: 输入与续接
- **WHEN** 两种模式发送问候、任务或恢复已有线程
- **THEN** 普通输入保留原文与附件，不追加平台参考块。仅在需补齐历史时单独提供授权历史，不重复发送已同步内容。

#### Scenario: 策略变更
- **WHEN** 模式、授权、技能版本或工具声明发生变化
- **THEN** 拒绝旧线程和进程复用，禁止旧指令及失效资源进入新请求；仅提示词变化且 CLI 支持覆盖时以新指令恢复原线程

#### Scenario: 升级后的旧线程与在途 Run
- **WHEN** 升级前创建的线程或旧协议 Run 在升级后被恢复
- **THEN** 旧线程按授权历史种子新建线程，旧协议待审批或可恢复 Run 以 `runtime_unavailable` 终止且不重放


### Requirement: 保留 Codex 原生能力
两种模式 MUST 保留 CLI 及部署策略支持的原生工具、技能发现、创建、安装、插件和子智能体能力，隔离其他用户与未授权宿主目录，关闭 CLI 自带记忆功能。

#### Scenario: 原生技能与同名平台技能并存
- **WHEN** 原生 skill-creator 和平台同名技能同时可用
- **THEN** 两者按来源区分，原生机制可用，平台版本只按需加载，互不覆盖

#### Scenario: 原生安装技能的可见范围
- **WHEN** 用户在某个 Codex 智能体中安装原生技能
- **THEN** 该技能仅在该用户的 Codex 智能体中可见，不进入其他用户目录或平台技能库

#### Scenario: 发现越界
- **WHEN** 检测到其他用户目录或未授权宿主来源
- **THEN** 拒绝不安全复用，重新隔离并验证，不能满足时拒绝启动


### Requirement: Nexus MCP 平台工具
两种提示词模式 MUST 至多注册一个 Run 级 `nexus` 服务，默认仅暴露 `toolbox`（`search`、`load`、`call`，按授权裁剪动作）；仅当存在要求平台沙箱的已绑定技能时额外暴露独立的受控工具 `run_skill`。第三方服务和原生工具独立管理。

#### Scenario: 发现范围与参数声明
- **WHEN** Codex 请求 `tools/list` 或调用 `toolbox(action="search")`
- **THEN** `toolbox` 的描述动态列出本 Run 授权业务工具的紧凑参数签名与用途，Schema 标注每个动作允许的字段；`search` 按主体返回过滤后的完整参数 Schema 与技能摘要，无扩展时不注册，不暴露未授权元数据

#### Scenario: 业务工具分派与参数纠偏
- **WHEN** Codex 通过 `toolbox(action="call")` 请求平台操作
- **THEN** 逐次复核参数、身份、资源、风险、审批和幂等，拒绝只读写入、未知动作、任意执行与脚本转发。已授权工具的参数格式错误返回脱敏字段级提示；越权或未知动作返回 `tool_not_allowed` 并记录审计，未知写入结果不得自动重试

#### Scenario: 原生草稿同步与免审批保存
- **WHEN** Codex 在 `skill-drafts/<name>/`、`.agents/skills/<name>/`、`.codex/skills/<name>/`（或指定工作区相对目录）创建或修改技能后，通过 `toolbox(action="call")` 请求 `save_skill` 或 `skill.import`
- **THEN** 系统按安全白名单（含 `references/`、`refs/`、`scripts/`、`assets/`、`templates/`）与 `O_NOFOLLOW` 校验读取目录（拒绝链接、越界、`.system` 等隐藏目录和非法路径，忽略 `__pycache__` 与 `agents/openai.yaml`），执行扫描并同步至平台草稿（支持新建与更新已有私有技能），无需人工审批直接发布新版本（保留官方技能目录原副本，仅清理平台草稿镜像）；扫描为 `dangerous` 时拒绝保存并返回具体原因。
- **AND** Codex 默认（`original`）与客户定制（`custom`）在工具与 Skill 机制上保持一致并遵循 Codex 官方行为：在多用户隔离边界内开放用户级 `runtime/.codex/skills` 读写、省略 `developerInstructions`、不预载平台 `skills:catalog`，平台已绑定技能统一通过 `toolbox` 按需读取；`custom` 的记忆模块提示词与审批策略与 Native 保持一致。

#### Scenario: 启用 Codex 即默认开放技能工具
- **WHEN** 部署设置 `[codex].enabled = true`（无需配置 `capabilities.isolated_skills`、`isolation.enforce` 或 `isolation.write_tenants`）
- **THEN** 所有空间的编辑器在非只读模式下均可直接启用 Codex 平台工具中的「技能」开关，技能草稿管理、同步、保存与回滚免人工审批。


### Requirement: 技能资料和脚本分离
平台 MUST 通过 Run 级 MCP 提供技能正文、允许的文本资料和独立的脚本执行入口，禁止将平台技能目录挂入 Codex。

#### Scenario: 读取技能资料
- **WHEN** 模型通过 load 提供 path
- **THEN** 复核资料权限与技能版本，仅返回清单内的有限大小文本。拒绝链接、隐藏文件、越界和脚本路径。

#### Scenario: 需要平台沙箱的脚本
- **WHEN** 技能要求平台沙箱
- **THEN** 不向原生目录投射受限脚本，仅通过专用 `run_skill` 工具复核授权、版本、哈希、审批及沙箱，禁止经 `toolbox.call` 转发。条件不满足时拒绝执行，不影响允许读取的纯文本。

#### Scenario: 撤权与回收
- **WHEN** 并发运行中某一方撤权、取消、崩溃或结束
- **THEN** 仅停止受影响进程、失效令牌并回收挂载和临时目录。恢复复核历史来源，不重放脚本，不污染其他会话。


### Requirement: 智能体级 Codex 配置
编辑器 SHALL 只提供 Codex 默认和平台定制两种 Codex 模式，保留模型选择。两种模式都保留 CLI 内置技能，按授权使用平台 MCP。启动超时、隔离与命令联网由部署控制，禁止客户端新增或修改这些限制。

#### Scenario: 切换运行模式
- **WHEN** 用户切换模式且省略历史运行限制
- **THEN** 版本和运行快照保留历史限制，Worker 重验限制，拒绝放宽部署安全策略。

#### Scenario: 创建和切换
- **WHEN** 新建 Codex 智能体或从平台定制切回 Codex 默认
- **THEN** 默认使用 Codex 默认指令。工具配置、技能和知识库在两种模式下均独立可见。平台定制显示角色提示词，预填参考 Native 的短模板并要求非空提示词。

#### Scenario: 选择工具与资源
- **WHEN** 任一提示词模式添加或移除技能、知识库
- **THEN** 自动关联的最小读权限随来源增减，手选工具独立计数。脚本默认关闭，新增可执行版本保存前须确认。

#### Scenario: 拒绝旧配置
- **WHEN** 接口提交或部署配置包含 `instruction_mode`
- **THEN** 接口返回 422，部署配置校验失败并提示删除该键

#### Scenario: 启用 Codex 即可定制提示词
- **WHEN** 部署仅设置 `[codex]` 的 `enabled = true` 且适配器安装完整
- **THEN** 编辑器 SHALL 开放两种提示词模式，平台定制使用随包提供的工具说明，无需声明版本或档案。

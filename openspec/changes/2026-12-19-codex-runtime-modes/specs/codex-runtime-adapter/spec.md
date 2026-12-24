## MODIFIED Requirements

### Requirement: Agent Resource Compatibility Validation for Codex Runtime
平台在发布 Codex 智能体时 MUST 校验模式、平台绑定、技能和运行时兼容性。两种提示词模式均允许平台绑定，拒绝仅限 Native 内部循环或依赖未验证能力的绑定，按实际动作授权。

#### Scenario: Codex 默认模式发布保留平台绑定
- **WHEN** 用户以 Codex 默认模式发布曾在客户定制模式下编辑过的智能体
- **THEN** 仅清除角色提示词，保留工具、技能和知识库绑定，按授权启动 Run 级 MCP

#### Scenario: 绑定知识库与只读检索工具的平台定制智能体保存成功
- **WHEN** 用户创建客户定制模式的 Codex 智能体并绑定知识库与 `search_knowledge`、`read_document` 工具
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
- **THEN** 两者共享 `CODEX_HOME` 但写入各自线程，共享获授权的用户业务目录，各自登记会话产物，文件登录凭据以原子替换维护，任一 Run 结束不影响另一 Run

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
- **THEN** 转换桥模式按每次真实模型请求保存完整 `messages`、`tools`、响应 `text`、`tool_calls` 与分次用量且不与 Turn 汇总重复计数；直连模式完整保存平台注入的指令、历史种子、参考数据、实际声明的平台 MCP 工具定义及本轮完整回复 `text` 与 `tool_calls`，不使用字数占位符替代系统指令

#### Scenario: 用户取消触发 turn/interrupt
- **WHEN** Codex Turn 运行中收到平台取消信号
- **THEN** 适配器向 `app-server` 发送 `turn/interrupt`，等待中断收尾并清理子进程组，Run 终态记录为 `cancelled`；若非用户取消而由进程退出或服务端中断结束，Run 终态记录为 `interrupted`

### Requirement: In-Flight Approval Bridge and Immediate Grant Revocation
适配器 MUST 将原生命令、文件和权限请求桥接为 ActionApprovalRecord 和 approval.requested，按请求标识转发用户决定并审计。平台 MCP 的 ActionGrantRecord 独立复核，不向原生操作扩权。

#### Scenario: 命令审批批准与拒绝
- **WHEN** Codex 发出命令、文件或权限审批
- **THEN** 进入 waiting_approval，展示具体范围。按协议回送批准范围或拒绝一次，平台不主动改变审批策略，未请求时不额外制造原生审批

#### Scenario: 无有效决定
- **WHEN** 请求超出部署边界、协议未知、用户拒绝、取消、超时、失租或无人值守无法确认
- **THEN** 不授予权限，记录原因并安全结束对应等待，迟到回复不生效

#### Scenario: 会话级放行在撤销后立即失效
- **WHEN** 用户撤销平台会话放行后再次调用平台工具
- **THEN** 立即重新校验并按需审批，原生批准记录不能替代平台授权

### Requirement: Subprocess Isolation and Run-Scoped MCP Tool Bridge
Codex 子进程 MUST 净化环境，隔离不同用户的工作区、会话产物、原生技能来源与凭据，`CODEX_HOME` 不加入沙箱可写根。不向 CLI 挂载平台技能、依赖和草稿。平台 MCP 使用限定主体、资源和操作的临时令牌，终态立即失效，长期只读端点不得获得写权限。

#### Scenario: CLI 安装在用户主目录
- **WHEN** 原生沙箱或独立执行环境需要重新执行 CLI
- **THEN** 仅只读提供实际安装的可执行文件和必要辅助程序，不开放整个主目录，工作区与会话产物仍按授权隔离

#### Scenario: 跨进程 MCP 临时令牌鉴权与终态失效
- **WHEN** Codex 持 Run 专属临时令牌通过 `toolbox` 调用知识库检索，并在终态后重试
- **THEN** 运行期间仅能检索当前 Run 用户有权访问且绑定在智能体范围内的知识库；Run 结束后的访问立即返回 `401 unauthorized`

#### Scenario: 只读自动化与共享认证来源
- **WHEN** 两个会话配置相同认证来源，其中一个只读任务未触发审批
- **THEN** 两者独立校验工作区授权，只读任务无法写入工作区、产物目录与 `CODEX_HOME`，无法保证隔离时拒绝启动

### Requirement: 保留 Codex 原生能力
两种模式 MUST 保留 CLI 及部署策略支持的原生工具、技能发现、创建、安装、插件和子智能体能力，隔离其他用户与未授权宿主目录，由 CLI 配置决定原生记忆、搜索、协作模式、规划、命令、文件和审批行为。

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

#### Scenario: 原生创建后导入
- **WHEN** 用户明确选择当前工作区的技能目录，通过 `toolbox(action="call")` 请求 `skill.import`
- **THEN** 校验边界、扫描内容并生成个人草稿。确认后复核摘要再发布，拒绝路径逃逸、静默覆盖、重复写入和自动企业共享

#### Scenario: 同类工具共存
- **WHEN** CLI 支持或缺少搜索能力，且平台搜索已映射并授权
- **THEN** 两种模式均保留平台搜索声明，不根据原生清单过滤；原生拒绝不触发平台自动重试。服务标识冲突时报告错误，不覆盖用户配置

#### Scenario: 零绑定创作
- **WHEN** 未绑定技能但已授权创作的交互用户请求新建平台技能
- **THEN** 允许经 toolbox 创建私有草稿，保存与回滚复核版本、审批和幂等，失败保留草稿，发布后显式绑定才可执行。只读或自动化拒绝写入

### Requirement: 智能体级 Codex 配置
编辑器 SHALL 只提供 Codex 默认和客户定制两种 Codex 模式，保留模型选择。两种模式都保留 CLI 内置技能，按授权使用平台 MCP。启动超时、隔离与命令联网由部署控制，禁止客户端新增或修改这些限制。

#### Scenario: 切换运行模式
- **WHEN** 用户切换模式且省略历史运行限制
- **THEN** 版本和运行快照保留历史限制，Worker 重验限制，拒绝放宽部署安全策略。

#### Scenario: 创建和切换
- **WHEN** 新建 Codex 智能体或从客户定制切回 Codex 默认
- **THEN** 默认使用 Codex 默认指令。工具配置、技能和知识库在两种模式下均独立可见。客户定制显示角色提示词，预填参考 Native 的短模板并要求非空提示词。

#### Scenario: 选择工具与资源
- **WHEN** 任一提示词模式添加或移除技能、知识库
- **THEN** 自动关联的最小读权限随来源增减，手选工具独立计数。脚本默认关闭，新增可执行版本保存前须确认。

#### Scenario: 拒绝旧配置
- **WHEN** 接口提交或部署配置包含 `instruction_mode`
- **THEN** 接口返回 422，部署配置校验失败并提示删除该键

#### Scenario: 启用 Codex 即可定制提示词
- **WHEN** 部署启用 Codex 且 CLI 已验证支持定制基础指令和安全执行
- **THEN** 无需另配工具说明档案或定制开关即可选择客户定制

#### Scenario: 两端表单与授权
- **WHEN** 个人或企业用户选择客户定制，仅填写角色，或切回默认
- **THEN** 允许无平台工具保存定制，拒绝空白角色。切回前提示清除角色并允许取消，保留资源选择。仅展示有效模型与预算参数、平台动作和授权来源，不展示原生工具源、版本或功能开关

## REMOVED Requirements

### Requirement: 受控线程与能力展示
**Reason**: 该要求按原生工具拼装说明并屏蔽项目约定，与两种模式共用原生执行的契约冲突。
**Migration**: 按「原生线程与能力展示」和「客户定制基础提示词」重建旧线程，沿用已授权历史与资源绑定。

## ADDED Requirements

### Requirement: 原生线程与能力展示
两种模式 MUST 由 Codex 执行和压缩，保留部署允许的原生能力。仅 Native 使用 Native 工具偏好。平台记录事件、审批、用量和实际限制，标明配置来源与观测边界。

#### Scenario: Codex 默认运行
- **WHEN** 用户发送普通请求
- **THEN** 不覆盖基础和开发者指令，按授权注册平台 MCP，不投射平台技能，允许 CLI 发现工作区内的 AGENTS.md，平台不放置全局 AGENTS.md。缺少平台 MCP 配置不阻塞启动。

#### Scenario: 原生项目约定
- **WHEN** 任一模式存在合法用户指令、已确认的项目和嵌套 AGENTS.md 或覆盖文件
- **THEN** CLI 按原生规则发现，平台不屏蔽、不复制、不修改；来源越界或信任无法验证时拒绝启动，确认变化后重建线程

#### Scenario: 输入与续接
- **WHEN** 两种模式发送问候、任务或恢复已有线程
- **THEN** 普通输入保留原文与附件，不追加平台参考块。仅在需补齐历史时单独提供授权历史，不重复发送已同步内容。

#### Scenario: 策略变更
- **WHEN** 模式、授权、技能版本或工具声明发生变化
- **THEN** 拒绝旧线程和进程复用，禁止旧指令及失效资源进入新请求；仅提示词变化且 CLI 支持覆盖时以新指令恢复原线程

#### Scenario: 升级后的旧线程与在途 Run
- **WHEN** 升级前创建的线程或旧协议 Run 在升级后被恢复
- **THEN** 旧线程按授权历史种子新建线程，旧协议待审批或可恢复 Run 以 `runtime_unavailable` 终止且不重放

### Requirement: 原生配置继承与部署隔离
两种模式 MUST 继承同一隔离环境的 CLI 默认行为，只有平台授权扩展可由 Nexus 以 MCP 形式追加。强制部署限制必须由独立边界落实。

#### Scenario: 与原生基线比较
- **WHEN** 对相同配置执行启动、恢复、分支、提交 Turn
- **THEN** 除必要的模型、目录、连接、会话及定制指令参数外，平台不覆盖沙箱、审批、联网、技能、插件、记忆、协作和功能开关，既不关闭已启用能力也不开启已关闭能力

#### Scenario: 边界不能落实
- **WHEN** 无法隔离其他用户、凭据、原生记忆或落实已发布的只读、严格、自动化及网络限制
- **THEN** 在提交 Turn 前以 runtime_capability_unavailable 拒绝并说明原因，禁止放宽旧限制或重写 CLI 策略后冒充原生运行

### Requirement: 客户定制基础提示词
系统 MUST 共享 Native 的通用提示词段落构建逻辑，保留各自执行循环与上下文管理。仅客户定制通过 baseInstructions 替换基础文本，两种模式均省略 developerInstructions。

#### Scenario: 默认无额外指令
- **WHEN** original 绑定了知识库、记忆和技能
- **THEN** 省略两个指令字段，不预载上述内容，仅按授权提供 MCP，消息原文与附件不变

#### Scenario: 定制的指令来源
- **WHEN** custom 启动、续聊或分支
- **THEN** 仅通过 baseInstructions 按缓存友好顺序一次加入共享核心行为与 Codex 通用执行边界、角色与职责、表达与语言/进度规范、参考边界、去代码化的 AGENTS.md 与工作指引、工作区与交付目录（含权限模式）、平台资源（含 MCP 与按需 run_skill 指引）、可用技能索引、知识库规范（含 `[ID:n]`）与目录，以及沉底的常驻记忆。空段省略；参考资料以轻量围栏与指令分离，每轮动态召回（`memory:recall`）随当轮用户输入附带而不污染 baseInstructions；不混入 Native 工具偏好或原生工具说明

#### Scenario: 去掉默认编程提示词并保留执行能力
- **WHEN** 客户定制处理业务任务，或需要编写脚本分析文件
- **THEN** 融合共享 Native 规则与 Codex 非编程通用能力（主动闭环、新建与既有精准修改平衡、`AGENTS.md` 作用域、高效检索与省 token 原则、交付核验、工作区文件不复述全文）。客户定制基础提示词不得包含平台预设的程序员身份、仓库巡检、代码风格、补丁工具名、Git 和代码评审等编程专属指令，不删除客户明确要求，不禁用原生编程工具或屏蔽项目指令

#### Scenario: 默认模式不预载也可调用
- **WHEN** 智能体已绑定记忆或知识库工具且本轮拥有所需授权
- **THEN** 默认模式不因跳过预热和上下文装配过滤工具。MCP 发现和调用仍复核有效开关、绑定、资源可见性及当前授权，停用和撤权后禁止访问

#### Scenario: 有授权资源与无资源
- **WHEN** 同一角色分别在有平台资源和无平台资源的上下文中运行
- **THEN** 有资源时按 Native 策略选取已授权偏好、长期记忆与知识库上下文，按需提示使用平台 MCP。无资源时保留角色、适用行为及实际工作区，不生成虚构的资源或 MCP 指引。两者都不复制工具 Schema

#### Scenario: 提示词来源撤权
- **WHEN** 记忆、知识库或技能在续聊前撤权
- **THEN** 重算客户指令与 MCP 目录，旧资料不得通过缓存、线程恢复或历史种子重新注入

#### Scenario: 定制指令不可用或上下文失效
- **WHEN** 无法保留 CLI 既有开发者或协作指令，或无法清除旧定制内容
- **THEN** 仅恢复不安全时以授权历史新建线程，首次注入也不安全时以 runtime_capability_unavailable 拒绝定制，不静默回退。默认模式可独立运行

### Requirement: 工具说明与观测来源
平台 MUST 删除版本化原生工具指南及其打包、自检和错误依赖，保留平台工具注册和授权。轨迹按真实来源记录。

#### Scenario: 没有原生工具说明资源
- **WHEN** 安装包不包含 tool_guidelines 文件或 CLI 出现新工具
- **THEN** 两种模式不因缺少工具说明而失败，不生成假定的工具列表，MCP 业务描述与参数校验保持有效

#### Scenario: 直连与模型转换
- **WHEN** 工具经直连或转换桥调用
- **THEN** 按真实事件、服务标识与调用 ID 关联，直连未知项标为未知，桥接保留实际请求及指令语义，不按名称猜测来源，不记录密钥，不重复计量

### Requirement: 客户定制工作区说明
客户定制 MUST 以相对路径说明共享业务目录与会话输出的用途，不暴露宿主绝对路径。

#### Scenario: 创建文件和导出
- **WHEN** 用户要求创建业务文件或显式要求下载
- **THEN** 默认在获授权的共享工作区创建业务文件，仅显式导出或下载使用当前会话输出目录，自动化仅描述获授权的输出范围

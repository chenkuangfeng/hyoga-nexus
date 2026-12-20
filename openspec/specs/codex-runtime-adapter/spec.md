# Codex 运行时适配器

以下为能力契约。实际可用性以部署探测和授权为准，未验证能力不得开放。待实现与待验收范围见[路线图第 7.2 节](../../../docs/roadmap.md)。跨运行时历史同步见[统一上下文](../unified-runtime-context/spec.md)。

## Requirements

### Requirement: 智能体基础指令与运行限制
编辑器 SHALL 允许选择原生（`default`）、自定义（`empty`）、精简（`minimal`）或跟随部署（不写入 `instruction_mode`）。原生保留内置基础指令，自定义清空内置基础指令。智能体提示词和资源绑定独立于该选择。

#### Scenario: 切换基础指令
- **WHEN** 用户在 Codex 基础指令之间切换并保存
- **THEN** 保留启动超时（1–120 秒，留空继承）、严格隔离与禁止命令联网的独立设置，部署强制的安全限制不可放宽

### Requirement: Codex App-Server Capability Probing and Gating
系统 MUST 支持探测 `codex` CLI 版本与 `app-server` `initialize` 协议能力，并以 `supported | unsupported | unverified` 三态能力矩阵对外报告 Codex 运行时能力；当部署未启用 `[codex].enabled`、CLI 缺失或版本低于 `0.125.0` 时，系统 MUST 拒绝执行 Codex Run 并返回稳定错误码，且不得将未验证的 `network_control` 能力报告为 `supported`。

#### Scenario: CLI 版本满足门槛且握手成功
- **WHEN** `codex --version` 返回 `>= 0.125.0` 且 `app-server` 完成 `initialize` / `initialized` 握手
- **THEN** 能力探测器返回 `text_stream`、`approvals`、`cancel`、`conversation_resume`、`native_shell`、`native_file_write` 为 `supported`，`execution_resume` 为 `unsupported`，`steer` 仅在独立验证通过后开放，`network_control` 为 `unverified`

#### Scenario: CLI 缺失或版本过低
- **WHEN** `codex` 二进制不存在或版本低于 `0.125.0`
- **THEN** 能力探测器将执行能力标记为 `unsupported`，运行该智能体时以稳定错误码 `runtime_unavailable` 失败

### Requirement: Agent Resource Compatibility Validation for Codex Runtime
平台在创建或更新 Codex 智能体时 MUST 校验平台绑定、技能和运行时兼容性。允许授权业务能力及兼容的旧绑定。拒绝仅限 Native 内部循环或依赖未验证能力的绑定。新协议按实际动作授权，不直接暴露旧工具。

#### Scenario: 编辑 Codex 智能体时保留全部配置入口
- **WHEN** 用户选择 Codex 运行时
- **THEN** 工具和技能卡片仍可见，不兼容项置灰并提示原因，批量选择与自动补齐不得绕过限制。切换时保留原绑定，保存前提示用户明确移除已知冲突或切回 Native。

#### Scenario: 绑定知识库与只读检索工具的 Codex 智能体保存成功
- **WHEN** 用户创建 `runtime_type = "codex"` 的智能体并绑定知识库与 `search_knowledge`、`read_document` 工具
- **THEN** 平台校验通过并持久化智能体配置

#### Scenario: 绑定仅 Native 内部工具被拒绝
- **WHEN** 用户为 `runtime_type = "codex"` 的智能体绑定 `delegate_task`、`todo` 或 `schedule_manage`
- **THEN** 平台拒绝保存并返回 422 配置错误，说明该工具不支持 Codex 运行时

#### Scenario: 平台模型协议转换
- **WHEN** Codex 选用平台模型凭据，自定义模型地址明确配置 Chat Completions 或 Anthropic Messages
- **THEN** Worker MUST 使用按 Run 隔离的 Responses 转换服务复用 Native 模型，真实密钥不得交给 CLI，工具由原审批链执行，保留 Responses 直连和文件登录

#### Scenario: 协议意外关闭
- **WHEN** 子进程在握手、线程准备、提交或执行 Turn 时断开
- **THEN** 系统必须保留中断阶段与可获得的原始退出码，不重发，不公开 stderr、密钥或地址；本机诊断可独立验证握手和查询当前模型协议

### Requirement: Session Thread Mapping, Resume and Fork
平台 MUST 在 `runtime_session_bindings` 中维护 `session_id` 与 Codex `thread_id` 的映射，并在工作区之外的受控目录隔离每个会话的 `CODEX_HOME`。新会话首次运行使用 `thread/start`；续聊使用 `thread/resume`（确认线程失效或无法安全同步时按授权检查结果拒绝或回退为携带已授权历史上下文种子的 `thread/start`）；完整会话分支在首次运行时通过 `thread/fork` 派生独立线程，消息截断分支从平台截断后的已授权历史启动新线程。

#### Scenario: 同一会话多轮对话恢复已有线程
- **WHEN** 已绑定 `thread_id` 的 Codex 会话提交第二轮用户消息，原线程授权与同步状态均有效
- **THEN** 适配器复用已验证的活跃线程或调用 `thread/resume` 恢复原 `thread_id` 并执行新 Turn，不丢失上一轮线程上下文

#### Scenario: 完整会话分支触发 thread/fork
- **WHEN** 用户对已完成且源线程授权与同步状态有效的 Codex 会话执行完整分支并在新分支会话发起首轮运行
- **THEN** 适配器基于源 `thread_id` 调用 `thread/fork`，将返回的新 `thread_id` 绑定到分支会话，原会话线程不受影响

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
Codex 子进程 MUST 净化环境，隔离会话、工作区、原生技能来源与凭据。仅额外允许当前 Run 授权的只读技能和依赖目录。平台 MCP 使用限定主体、资源和操作的临时令牌，终态立即失效，长期只读端点不得获得写权限。

#### Scenario: 跨进程 MCP 临时令牌鉴权与终态失效
- **WHEN** Codex 持 Run 专属临时令牌通过 `toolbox` 的 call 动作检索已绑定知识库，并在终态后重试
- **THEN** 运行期间仅能检索当前 Run 用户有权访问且绑定在智能体范围内的知识库；Run 结束后的访问立即返回 `401 unauthorized`

#### Scenario: 只读自动化与共享认证来源
- **WHEN** 两个会话配置相同认证来源，其中一个只读任务未触发审批
- **THEN** 两者的运行目录独立，只读任务无法写入工作区与产物目录，无法保证隔离时拒绝启动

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
平台 MUST 复核运行、用户、智能体及版本，隔离长期端点。新协议只通过 `toolbox` 的 call 请求获授权的平台业务变更，由 Worker 复核审批。原生本地创建不自动写入平台。

#### Scenario: 已绑定的技能被加载
- **WHEN** 同一智能体分别通过 Native 和 Codex 读取技能
- **THEN** 正文和附件采用相同授权与版本选择，权限撤销、身份不符或令牌失效后拒绝读取

#### Scenario: 模型请求保存技能
- **WHEN** 获准的交互运行收到保存或回滚请求
- **THEN** 平台逐次审批，提交前复核内容与版本，拒绝或重复回调不得产生额外变更

### Requirement: 受控线程与能力展示
平台 MUST 保留受允许的 Codex 原生能力，隔离未授权宿主来源，支持默认、精简或空基础指令。仅 Native 使用 Native 工具偏好，平台技能不自动绑定。切换运行时保留既有配置。

#### Scenario: 策略变更或 CLI 不支持隔离
- **WHEN** 已有线程策略与当前环境不符或严格模式无法确认技能隔离
- **THEN** 不复用旧线程，无法满足隔离时拒绝运行

#### Scenario: 精简模式下首轮纯问候
- **WHEN** 使用 minimal 或 empty，首轮仅发送 hi
- **THEN** 不注入 CLI 权限长文、环境块、技能和知识库目录、常驻记忆，保留角色与原始问候，实际沙箱与审批不变。常规任务仍提供授权资料。

#### Scenario: 脚本执行独立授权
- **WHEN** Codex 请求平台脚本
- **THEN** 仅在授权、沙箱、依赖与审批要求满足时由 Codex 原生 Shell 执行。禁止使用 MCP run、call 转发脚本或自动回退到旧脚本回调。

### Requirement: 保留 Codex 原生能力
新协议 MUST 保留 CLI 及部署策略支持的原生工具、技能发现、创建、安装、插件和子智能体能力，隔离未授权宿主目录。

#### Scenario: 原生技能与同名平台技能并存
- **WHEN** 原生 skill-creator 和平台同名技能同时可用
- **THEN** 两者按来源区分，原生机制可用，平台版本只按需加载，互不覆盖

#### Scenario: 发现越界或线程策略变化
- **WHEN** 检测到其他用户目录、未授权宿主来源或旧协议线程
- **THEN** 拒绝不安全复用，重新隔离并验证，不能满足时拒绝启动

### Requirement: 单个 Nexus MCP 工具
新协议 MUST 在有平台授权时只注册一个 MCP Server `nexus` 和一个工具 `toolbox`，仅支持 search、load、call。独立第三方服务及 Codex 原生工具单独计数。

#### Scenario: 发现范围
- **WHEN** 请求 tools/list 或搜索工具与技能
- **THEN** 平台服务只列 `toolbox`，按主体过滤搜索结果、来源和参数。无平台授权时不注册，禁止全量注入目录或未授权元数据

#### Scenario: 业务工具分派
- **WHEN** call 请求已注册的平台或观澜操作
- **THEN** 按具体动作重新校验参数、资源、风险、审批、审计和幂等。只读令牌不能写入，拒绝未知动作、旧桥、任意执行和脚本转发

#### Scenario: 原生创建后导入
- **WHEN** 用户明确选择当前工作区的技能目录，通过 call 请求 skill.import
- **THEN** 校验边界及内容并扫描，仅生成个人草稿。用户确认后复核摘要再发布。拒绝路径逃逸、静默覆盖、重复写入和自动企业共享

### Requirement: 按需只读投射和原生执行
平台 MUST 只投射当前 Run 授权的不可变版本和匹配的依赖环境。Codex 自行读取并通过原生 Shell 执行。

#### Scenario: 真实环境加载与执行
- **WHEN** 完整终端已授权且 load 成功
- **THEN** 入口、附件与匹配的解释器在真实沙箱内可访问且不可修改，原生 Shell 产生退出状态、输出及授权产物，脚本不可读取平台凭据

#### Scenario: 不支持的执行环境
- **WHEN** 只读模式、受控模式无法强制限制命令、构建失败或目标环境不匹配
- **THEN** 禁止执行并报告原因，允许的纯文本技能不依赖解释器。不得把文件系统只读当作禁止执行的保证

#### Scenario: 撤权与回收
- **WHEN** 两个租户并发加载同名技能，任一 Run 撤权、取消、崩溃或结束
- **THEN** 目录相互隔离，受影响进程停止、令牌失效、挂载和临时目录回收，恢复时复核历史来源，禁止重放脚本或污染其他会话

### Requirement: 智能体级 Codex 配置
编辑器 SHALL 区分 Native 和 Codex，只有 Codex 展示基础指令、启动超时、强制严格隔离和禁止命令联网。

#### Scenario: 发布和执行
- **WHEN** 智能体发布后由 Codex 执行
- **THEN** 使用版本中显式配置的指令和 1–120 秒启动超时，未设置的参数继承部署配置，不能放宽部署隔离或网络限制。

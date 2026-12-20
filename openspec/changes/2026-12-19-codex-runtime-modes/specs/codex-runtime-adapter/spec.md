## RENAMED Requirements

- FROM: `### Requirement: 单个 Nexus MCP 工具`
- TO: `### Requirement: Nexus MCP 平台工具`

## MODIFIED Requirements

### Requirement: Agent Resource Compatibility Validation for Codex Runtime
平台在发布 Codex 智能体时 MUST 校验模式、平台绑定、技能和运行时兼容性。仅自定义模式允许平台绑定，拒绝仅限 Native 内部循环或依赖未验证能力的绑定，按实际动作授权。

#### Scenario: 原生模式发布剔除平台配置
- **WHEN** 用户以原生模式发布曾在自定义模式下编辑过的智能体
- **THEN** 版本快照不含系统提示词、工具、技能和知识库绑定，执行时不启动平台 MCP

#### Scenario: 绑定知识库与只读检索工具的自定义智能体保存成功
- **WHEN** 用户创建自定义模式的 Codex 智能体并绑定知识库与 `search_knowledge`、`read_document` 工具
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
平台 MUST 在 `runtime_session_bindings` 中维护 `session_id` 与 Codex `thread_id` 的映射，并在工作区之外按 `(tenant_id, principal_id)` 隔离用户级 `CODEX_HOME`。线程归属以绑定为准，Worker 只恢复或分支本会话绑定或已授权来源的线程。新会话首次运行使用 `thread/start`；续聊使用 `thread/resume`（确认线程失效或无法安全同步时按授权检查结果拒绝或回退为携带已授权历史上下文种子的 `thread/start`）；完整会话分支在首次运行时直接通过 `thread/fork` 派生独立线程，消息截断分支从平台截断后的已授权历史启动新线程。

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

### Requirement: Subprocess Isolation and Run-Scoped MCP Tool Bridge
Codex 子进程 MUST 净化环境，隔离用户、会话工作区、原生技能来源与凭据，`CODEX_HOME` 不加入沙箱可写根。仅额外允许当前 Run 授权的只读技能和依赖目录。平台 MCP 使用限定主体、资源和操作的临时令牌，终态立即失效，长期只读端点不得获得写权限。

#### Scenario: 跨进程 MCP 临时令牌鉴权与终态失效
- **WHEN** Codex 持 Run 专属临时令牌通过 `toolbox` 调用知识库检索，并在终态后重试
- **THEN** 运行期间仅能检索当前 Run 用户有权访问且绑定在智能体范围内的知识库；Run 结束后的访问立即返回 `401 unauthorized`

#### Scenario: 只读自动化与共享认证来源
- **WHEN** 两个会话配置相同认证来源，其中一个只读任务未触发审批
- **THEN** 两者的工作区独立，只读任务无法写入工作区、产物目录与 `CODEX_HOME`，无法保证隔离时拒绝启动

### Requirement: Codex 按运行授权共享平台技能
平台 MUST 复核运行、用户、智能体及版本，隔离长期端点。平台业务变更只经 `toolbox` 的 call 动作提交，由 Worker 逐次审批。原生本地创建不自动写入平台。

#### Scenario: 已绑定的技能被加载
- **WHEN** 自定义模式绑定可兼容技能并通过 `toolbox` 检索与加载
- **THEN** 按与 Native 相同的授权和版本选择只读提供正文和允许的资源，不在系统提示词中注入全量技能目录。同名来源互不覆盖，撤权后停止访问。

#### Scenario: 模型请求保存技能
- **WHEN** 获准的交互运行请求保存或回滚
- **THEN** 提交前复核内容和版本，拒绝或重复回调不得产生额外变更

### Requirement: 受控线程与能力展示
两种模式 MUST 由 Codex 执行和压缩，保留部署允许的原生能力。仅 Native 使用 Native 工具偏好。平台记录事件、审批、用量和实际限制，标明配置来源与观测边界。

#### Scenario: 原生运行
- **WHEN** 用户发送普通请求
- **THEN** 不覆盖基础和开发者指令，不注册平台 MCP 或投射平台技能，允许 CLI 发现工作区内的 AGENTS.md，平台不放置全局 AGENTS.md。缺少平台 MCP 配置不阻塞启动。

#### Scenario: 自定义运行的系统提示词
- **WHEN** 自定义模式启动线程
- **THEN** baseInstructions 依次包含角色提示词、按本轮开放原生工具裁剪的工具说明、进展与语言等通用行为、可读知识库名称和简短权限说明；不包含编码规范段落、常驻记忆、全量技能目录或 CLI 默认权限与环境长文，不写 developerInstructions

#### Scenario: 自定义运行屏蔽 AGENTS.md
- **WHEN** 工作区多层目录存在 AGENTS.md、覆盖文件或备用文件
- **THEN** 不自动注入这些文件，不修改源文件；`CODEX_HOME` 存在全局指令文件或部署未声明 `custom_mode=true` 时拒绝启动

#### Scenario: 部署声明版本相关能力
- **WHEN** 部署未在 `[codex]` 中声明 `custom_mode`、`isolated_skills` 或 `steer`
- **THEN** 对应能力的运行以 `runtime_capability_unavailable` 终止并保留原因；检测到的 CLI 版本只用于最低协议门槛和诊断，不自动放行能力

#### Scenario: 自定义模式提示词档案
- **WHEN** `custom_mode=true` 但 `prompt_profile` 为空或对应工具说明档案不存在
- **THEN** 配置校验或运行准备阶段拒绝启动，不退回内置或其它版本的提示词

#### Scenario: CLI 加固开关随版本调整
- **WHEN** 运维更换 CLI 后 `[codex.features]` 中的键名不被该版本接受
- **THEN** Worker 自检报告 configuration 诊断，运行拒绝启动；按新版本键名更新配置并可重新验证后恢复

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
自定义模式 MUST 至多注册一个 Run 级 `nexus` 服务，默认仅暴露 `toolbox`（`search`、`load`、`call`，按授权裁剪动作）；仅当存在要求平台沙箱的已绑定技能时额外暴露独立的受控工具 `run_skill`。第三方服务和原生工具独立管理。

#### Scenario: 发现范围与参数声明
- **WHEN** Codex 请求 `tools/list` 或调用 `toolbox(action="search")`
- **THEN** `toolbox` 的描述动态列出本 Run 授权业务工具的紧凑参数签名与用途，Schema 标注每个动作允许的字段；`search` 按主体返回过滤后的完整参数 Schema 与技能摘要，无扩展时不注册，不暴露未授权元数据

#### Scenario: 业务工具分派与参数纠偏
- **WHEN** Codex 通过 `toolbox(action="call")` 请求平台操作
- **THEN** 逐次复核参数、身份、资源、风险、审批和幂等，拒绝只读写入、未知动作、任意执行与脚本转发。已授权工具的参数格式错误返回脱敏字段级提示；越权或未知动作返回 `tool_not_allowed` 并记录审计，未知写入结果不得自动重试

#### Scenario: 原生创建后导入
- **WHEN** 用户明确选择当前工作区的技能目录，通过 `toolbox(action="call")` 请求 `skill.import`
- **THEN** 校验边界、扫描内容并生成个人草稿。确认后复核摘要再发布，拒绝路径逃逸、静默覆盖、重复写入和自动企业共享

### Requirement: 按需只读投射和原生执行
平台 MUST 仅提供当前 Run 授权的不可变版本。原生脚本和平台沙箱脚本分别执行，禁止自动切换执行环境。

#### Scenario: 真实环境加载与执行
- **WHEN** 原生终端获授权且 `toolbox(action="load")` 成功且依赖和执行环境匹配
- **THEN** 脚本和依赖只读，原生 Shell 返回退出状态、输出和授权产物，无法读取平台凭据

#### Scenario: 需要平台沙箱的脚本
- **WHEN** 技能要求平台沙箱
- **THEN** 不向原生目录投射受限脚本，仅通过专用 `run_skill` 工具复核授权、版本、哈希、审批及沙箱，禁止经 `toolbox.call` 转发。条件不满足时拒绝执行，不影响允许读取的纯文本。

#### Scenario: 撤权与回收
- **WHEN** 并发运行中某一方撤权、取消、崩溃或结束
- **THEN** 仅停止受影响进程、失效令牌并回收挂载和临时目录。恢复复核历史来源，不重放脚本，不污染其他会话。

### Requirement: 智能体级 Codex 配置
编辑器 SHALL 只提供原生和自定义两种 Codex 模式，保留模型选择。两种模式均可设置启动超时（1–120 秒，留空继承）、开启严格隔离或禁用命令联网，不得放宽部署策略。

#### Scenario: 创建和切换
- **WHEN** 新建 Codex 智能体或从自定义切回原生
- **THEN** 默认原生，隐藏提示词、工具、技能和知识库，发布时剔除。自定义显示这些字段，预填参考 Native 的短模板并要求非空提示词。

#### Scenario: 迁移已有版本
- **WHEN** 执行升级迁移
- **THEN** 有平台绑定或非默认角色提示词的 Codex 版本写入 custom，其余写入 original，并删除旧配置键；回滚任一版本按其迁移后的模式执行

#### Scenario: 拒绝旧配置
- **WHEN** 接口提交或部署配置包含 `instruction_mode`
- **THEN** 接口返回 422，部署配置校验失败并提示删除该键

## ADDED Requirements

### Requirement: Codex 部署配置分组与语义化功能键
部署 `[codex]` MUST 按 `capabilities`、`isolation`、`feature_keys` 分组：能力声明放在 `[codex.capabilities]`，隔离与试点名单放在 `[codex.isolation]`，CLI 加固开关只配置语义槽位到功能键名的映射，布尔值由平台固定。旧键、未知键和重复映射 MUST 在配置加载时拒绝并给出替代项。

#### Scenario: 按分组配置
- **WHEN** 部署声明 `capabilities.custom_mode=true`、`capabilities.prompt_profile`、`isolation.enforce=true` 与 `isolation.write_tenants`
- **THEN** 配置校验通过，Worker 使用对应的能力与隔离策略，API 能力矩阵反映声明值

#### Scenario: 旧键迁移
- **WHEN** 配置仍包含 `codex_bin`、`auth_mode`、`codex_home`、`startup_timeout_seconds`、`strict_isolation`、`skill_write_tenants`、`native_shell_tenants` 或 `[codex.features]`
- **THEN** 配置加载失败并指出对应的新键，不静默按旧值运行

#### Scenario: CLI 功能键改名
- **WHEN** 所装 CLI 把记忆开关从 `memories` 改为其他名字
- **THEN** 只修改 `[codex.feature_keys].memory`，平台仍按 `false` 发送；键名为空时跳过该开关

#### Scenario: 未知键
- **WHEN** `[codex]` 或其子表出现拼写错误或其他未知键
- **THEN** 配置加载失败并指出未知键，避免静默忽略

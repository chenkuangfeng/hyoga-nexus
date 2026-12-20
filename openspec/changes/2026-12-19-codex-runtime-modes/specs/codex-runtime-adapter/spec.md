## RENAMED Requirements

- FROM: `### Requirement: 单个 Nexus MCP 工具`
- TO: `### Requirement: Nexus MCP 平台工具`

## MODIFIED Requirements

### Requirement: Agent Resource Compatibility Validation for Codex Runtime
平台在发布 Codex 智能体时 MUST 校验模式、平台绑定、技能和运行时兼容性。两种提示词模式均允许平台绑定，拒绝仅限 Native 内部循环或依赖未验证能力的绑定，按实际动作授权。

#### Scenario: Codex 默认模式发布保留平台绑定
- **WHEN** 用户以 Codex 默认模式发布曾在平台定制模式下编辑过的智能体
- **THEN** 仅清除角色提示词，保留工具、技能和知识库绑定，按授权启动 Run 级 MCP

#### Scenario: 绑定知识库与只读检索工具的平台定制智能体保存成功
- **WHEN** 用户创建平台定制模式的 Codex 智能体并绑定知识库与 `search_knowledge`、`read_document` 工具
- **THEN** 平台校验通过并持久化智能体配置

#### Scenario: 绑定仅 Native 内部工具被拒绝
- **WHEN** 用户为 Codex 智能体绑定 `delegate_task` 或 `todo`
- **THEN** 平台拒绝保存并返回 422 配置错误，说明该工具不支持 Codex 运行时

#### Scenario: 平台模型协议转换
- **WHEN** Codex 选用平台模型凭据，自定义模型地址明确配置 Chat Completions 或 Anthropic Messages
- **THEN** Worker MUST 使用按 Run 隔离的 Responses 转换服务复用 Native 模型，真实密钥不得交给 CLI，工具由原审批链执行，保留 Responses 直连和文件登录

#### Scenario: 协议意外关闭
- **WHEN** 子进程在握手、线程准备、提交或执行 Turn 时断开
- **THEN** 系统必须保留中断阶段与可获得的原始退出码，不重发，不公开 stderr、密钥或地址；本机诊断可独立验证握手和查询当前模型协议

### Requirement: Session Thread Mapping, Resume and Fork
平台 MUST 在 `runtime_session_bindings` 中维护 `session_id` 与 Codex `thread_id` 的映射，并在用户业务工作目录之外按 `(tenant_id, principal_id)` 隔离用户级 `CODEX_HOME`（用户根下的 `runtime/.codex/`）。线程归属以绑定为准，Worker 只恢复或分支本会话绑定或已授权来源的线程。新会话首次运行使用 `thread/start`；续聊使用 `thread/resume`（确认线程失效或无法安全同步时按授权检查结果拒绝或回退为携带已授权历史上下文种子的 `thread/start`）；完整会话分支在首次运行时直接通过 `thread/fork` 派生独立线程，消息截断分支从平台截断后的已授权历史启动新线程。

#### Scenario: 同一会话多轮对话恢复已有线程
- **WHEN** 已绑定 `thread_id` 的 Codex 会话提交第二轮用户消息，原线程授权与同步状态均有效
- **THEN** 适配器复用已验证的活跃线程或调用 `thread/resume` 恢复原 `thread_id` 并执行新 Turn，不丢失上一轮线程上下文

#### Scenario: 完整会话分支触发 thread/fork
- **WHEN** 用户对已完成且源线程授权与同步状态有效的 Codex 会话执行完整分支并在新分支会话发起首轮运行
- **THEN** 适配器在同一用户级 `CODEX_HOME` 内基于源 `thread_id` 调用 `thread/fork`，不复制 rollout，将新 `thread_id` 绑定到分支会话，原会话线程不受影响

#### Scenario: 同一用户并发会话
- **WHEN** 同一用户的两个会话同时运行 Codex
- **THEN** 两者共享 `CODEX_HOME` 但写入各自线程，共享业务工作区，产物目录按会话隔离，文件登录凭据以原子替换维护，任一 Run 结束不影响另一 Run

#### Scenario: 删除会话与移除成员
- **WHEN** 用户删除 Codex 会话，或成员被移出空间
- **THEN** 前者删除该会话绑定线程的 rollout，后者删除整个用户级 `CODEX_HOME`，其他用户与会话不受影响

### Requirement: Subprocess Isolation and Run-Scoped MCP Tool Bridge
Codex 子进程 MUST 净化环境，隔离不同用户的工作区、会话产物、原生技能来源与凭据，`CODEX_HOME` 不加入沙箱可写根。Codex 进程不得挂载平台技能、草稿或依赖目录。平台 MCP 使用限定主体、资源和操作的临时令牌，终态立即失效，长期只读端点不得获得写权限。命名权限档位 MUST 只读放行实际存在的 CLI 可执行文件安装路径，使沙箱内的命令进程可以重新执行自身；不得因此放行整个用户主目录。

#### Scenario: 跨进程 MCP 临时令牌鉴权与终态失效
- **WHEN** Codex 持 Run 专属临时令牌通过 `toolbox` 调用知识库检索，并在终态后重试
- **THEN** 运行期间仅能检索当前 Run 用户有权访问且绑定在智能体范围内的知识库；Run 结束后的访问立即返回 `401 unauthorized`

#### Scenario: 只读自动化与共享认证来源
- **WHEN** 两个会话配置相同认证来源，其中一个只读任务未触发审批
- **THEN** 认证来源不授予文件权限，同一空间同一用户仅共享获授权工作文件，只读任务无法写入工作区、产物目录与 `CODEX_HOME`，无法保证隔离时拒绝启动

#### Scenario: CLI 安装在用户主目录
- **WHEN** Codex CLI 安装在用户主目录并通过命名权限档位启动
- **THEN** 沙箱内命令可执行且工作区与当前会话输出仍按授权读写，只有 CLI 实际可执行路径获得只读访问

### Requirement: Codex 按运行授权共享平台技能
平台 MUST 复核运行、用户、智能体及版本，隔离长期端点。平台业务变更只经 `toolbox` 的 call 动作提交，由 Worker 逐次审批。原生本地创建不自动写入平台。

#### Scenario: 已绑定的技能被加载
- **WHEN** 任一提示词模式绑定可兼容技能并通过 `toolbox` 检索与加载
- **THEN** 按与 Native 相同的授权和版本选择只读提供正文和允许的资源，不在系统提示词中注入全量技能目录。同名来源互不覆盖，撤权后停止访问。

#### Scenario: 模型请求保存技能
- **WHEN** 获准的交互运行请求保存或回滚
- **THEN** 提交前复核内容和版本，拒绝或重复回调不得产生额外变更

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
两种提示词模式 MUST 至多注册一个 Run 级 `nexus` 服务，默认仅暴露 `toolbox`（`search`、`load`、`call`，按授权裁剪动作）；仅当存在已绑定的可执行平台脚本且满足执行准入时额外暴露独立的受控工具 `run_skill`。第三方服务和原生工具独立管理。

#### Scenario: 发现范围与参数声明
- **WHEN** Codex 请求 `tools/list` 或调用 `toolbox(action="search")`
- **THEN** `toolbox` 的描述动态列出本 Run 授权业务工具的紧凑参数签名与用途，Schema 标注每个动作允许的字段；`search` 按主体返回过滤后的完整参数 Schema 与技能摘要，无扩展时不注册，不暴露未授权元数据

#### Scenario: 业务工具分派与参数纠偏
- **WHEN** Codex 通过 `toolbox(action="call")` 请求平台操作
- **THEN** 逐次复核参数、身份、资源、风险、审批和幂等，拒绝只读写入、未知动作、任意执行与脚本转发。已授权工具的参数格式错误返回脱敏字段级提示；越权或未知动作返回 `tool_not_allowed` 并记录审计，未知写入结果不得自动重试

#### Scenario: 原生创建后导入
- **WHEN** 用户明确选择当前工作区的技能目录，通过 `toolbox(action="call")` 请求 `skill.import`
- **THEN** 校验边界、扫描内容并生成个人草稿。确认后复核摘要再发布，拒绝路径逃逸、静默覆盖、重复写入和自动企业共享

## REMOVED Requirements

### Requirement: 按需只读投射和原生执行
**Reason**: 平台脚本统一经独立 MCP 入口交给平台执行，Codex 无需直接访问脚本目录。
**Migration**: 首次部署不安装专用挂载组件，无历史数据处理。

### Requirement: 受控线程与能力展示
**Reason**: 首次部署不处理历史协议在途任务，运行行为由「Codex 线程执行与能力声明」完整规定。
**Migration**: 无历史数据处理。

### Requirement: 智能体级 Codex 配置
**Reason**: 首次部署只接受目标配置，表单行为由「Codex 模式与模型表单」规定。
**Migration**: 无历史数据处理。

## ADDED Requirements

### Requirement: Codex 线程执行与能力声明
两种模式 MUST 由 Codex 执行和压缩，保留部署允许的原生能力。仅 Native 使用 Native 工具偏好。平台记录事件、审批、用量和实际限制，标明配置来源与观测边界。

#### Scenario: Codex 默认运行
- **WHEN** 用户发送普通请求
- **THEN** 不覆盖基础和开发者指令，按授权注册平台 MCP，不投射平台技能，允许 CLI 发现工作区内的 AGENTS.md，平台不放置全局 AGENTS.md。缺少平台 MCP 配置不阻塞启动。

#### Scenario: 平台定制运行的系统提示词
- **WHEN** 平台定制模式启动线程
- **THEN** baseInstructions 依次包含角色提示词、按本轮开放原生工具裁剪的工具说明、进展与语言等通用行为、可读知识库名称、用户工作区与本会话输出相对路径和简短权限说明。用户请求创建的文件默认写入共享工作区，会话输出目录只用于用户明确要求导出或下载的文件。自动化仅允许访问授权输出，提示词不得包含宿主绝对路径；不包含编码规范段落、常驻记忆、全量技能目录或 CLI 默认权限与环境长文，不写 developerInstructions

#### Scenario: 平台定制运行屏蔽 AGENTS.md
- **WHEN** 工作区多层目录存在 AGENTS.md、覆盖文件或备用文件
- **THEN** 不自动注入这些文件，不修改源文件；`CODEX_HOME` 存在全局指令文件时拒绝启动

#### Scenario: 部署声明版本相关能力
- **WHEN** 部署未在 `[codex.capabilities]` 中声明 `isolated_skills` 或 `steer`
- **THEN** 对应能力的运行以 `runtime_capability_unavailable` 终止并保留原因；检测到的 CLI 版本只用于最低协议门槛和诊断，不自动放行能力

#### Scenario: 平台定制模式提示词档案
- **WHEN** 平台定制所需内置工具说明缺失或损坏
- **THEN** 自检报告资源错误，拒绝启动定制模式，默认模式仍可用

#### Scenario: CLI 加固开关随版本调整
- **WHEN** CLI 不接受平台固定的加固键名
- **THEN** Worker 自检报告 configuration 诊断，运行拒绝启动；更新适配器并可重新验证后恢复

#### Scenario: 输入与续接
- **WHEN** 两种模式发送问候、任务或恢复已有线程
- **THEN** 普通输入保留原文与附件，不追加平台参考块。仅在需补齐历史时单独提供授权历史，不重复发送已同步内容。

#### Scenario: 策略变更
- **WHEN** 模式、授权、技能版本或工具声明发生变化
- **THEN** 拒绝旧线程和进程复用，禁止旧指令及失效资源进入新请求；仅提示词变化且 CLI 支持覆盖时以新指令恢复原线程

### Requirement: Codex 模式与模型表单
编辑器 SHALL 只提供 Codex 默认和平台定制两种 Codex 模式，保留模型选择。个人与企业编辑器 MUST 移除启动超时、严格隔离、禁止命令联网及恢复继承控件，只展示实际生效的生成参数和预算。

#### Scenario: 创建和切换
- **WHEN** 新建 Codex 智能体或从平台定制切回 Codex 默认
- **THEN** 默认使用 Codex 默认指令。工具配置、技能和知识库在两种模式下均独立可见。平台定制显示角色提示词，预填参考 Native 的短模板并要求非空提示词。

#### Scenario: 新建和编辑
- **WHEN** 用户新建或切换模式并保存
- **THEN** 新建只提交模式作为 Codex 专属配置，保留模型和推理强度，隐藏无效温度及 Native 摘要参数。切回默认提示清除角色并保留绑定

#### Scenario: 已有限制
- **WHEN** 编辑旧版本或通过 API 伪造覆盖项
- **THEN** 服务端保留既有限制并拒绝新增或改写覆盖项，Worker 取当前部署与已存策略的更严格边界

#### Scenario: 能力不可用
- **WHEN** 部署未验证相应能力或已收紧策略
- **THEN** 两端表单展示原因并阻止不允许的操作，已有配置不静默改写。服务端拒绝越权提交，Worker 复核当前限制

### Requirement: 精简部署与表单边界
部署 MUST 仅接受顶层 enabled、bin、login_source 与 capabilities、isolation 两组白名单。默认禁用，启用后使用平台模型，启动超时默认 15 秒。智能体 MUST NOT 配置认证来源、物理路径、能力声明或空间授权。

#### Scenario: 最小配置与认证
- **WHEN** 只配置 enabled=true 且 CLI 和平台模型可用
- **THEN** Codex 默认和平台定制均可用，严格技能隔离和追加指令默认关闭。显式设置 login_source 时仅用指定文件认证，失败不切换身份，路径不下发表单

#### Scenario: 能力与权限
- **WHEN** 部署声明 isolated_skills 或 steer
- **THEN** 分别按声明验证严格技能隔离和追加指令。强制隔离须有已验证隔离能力，写技能须强制隔离，脚本执行须额外满足平台执行准入

#### Scenario: 加固与输入校验
- **WHEN** 部署覆盖部分 CLI 加固键名或提交未知参数
- **THEN** 拒绝键名覆盖、未知参数和无效组合。加固键名和值由平台固定

### Requirement: Codex 通过 MCP 使用平台技能
两种模式 MUST 只经 Run 级 MCP 访问平台技能。Native 和 Codex 共用平台技能服务、授权、版本校验、执行环境与审计。Codex 自带技能与终端继续由原生策略管理。

#### Scenario: 无挂载读取
- **WHEN** 模型通过 toolbox 搜索、加载技能或用 load 的 path 读取附属资料
- **THEN** 逐次校验对应动作、来源、版本与资源路径，只返回允许的正文、清单或文本，不返回脚本源码、宿主路径或凭据，不创建 Codex 专用挂载

#### Scenario: 平台脚本执行
- **WHEN** 获授权的交互任务请求执行已绑定脚本
- **THEN** 只通过独立 run_skill 复核执行权限、摘要、参数、审批与幂等，复用平台执行服务，返回受限输出、退出状态和授权产物引用。禁止经 toolbox.call 或原生终端代执行

#### Scenario: 执行受限或中止
- **WHEN** 仅可读、未授权、自动化、档位为 Local、隔离未验收或依赖缺失
- **THEN** 不开放相应执行能力或拒绝脚本，不降级执行，保留授权的资料读取。撤权、取消或失租时停止受影响执行并回收临时资源，不重放未知结果

### Requirement: Codex 工具与资源选择
个人和企业编辑器 MUST 使用「Codex 默认」和「平台定制」，接口值保持 original 和 custom。两种模式均按用途组织可选操作，原生能力只读展示。仅平台定制要求填写角色，平台工具可不选。

#### Scenario: 工具来源分组
- **WHEN** 用户打开 Codex 运行时的工具设置
- **THEN** 编辑器只显示「平台工具」，按公开能力卡片整卡开关，相同功能以 Codex 工具为准；Codex 原生工具随 CLI 版本、模型元数据和部署开关变化，不在编辑器固定列出。技能卡聚合技能创作、版本管理和脚本执行

#### Scenario: 轨迹显示实际工具标识
- **WHEN** 用户查看一次模型请求的工具定义
- **THEN** 工具名称显示请求中的实际标识（如 `exec_command`、`mcp__nexus__toolbox`），不替换为本地化名称，便于核对版本和配置差异；会话过程仍使用本地化名称

#### Scenario: 工具名称本地化
- **WHEN** 用户查看智能体工具设置或运行轨迹
- **THEN** 公开能力卡片和动作显示当前界面语言的业务名称，不显示 `read`、`exec_command`、`mcp__nexus__toolbox` 等内部标识；缺少翻译时才回退到原始标识

#### Scenario: 选择与计数
- **WHEN** 用户选择网页搜索和查看定时任务，绑定一个技能与一个知识库
- **THEN** 显示两项手选工具、一个技能和一个知识库。依赖单列来源，不重复计数，不显示内部协议名，不自动授予执行、管理或写权限

#### Scenario: 权限来源与撤销
- **WHEN** 两个技能共享依赖，用户移除其中一个并保存再打开
- **THEN** 其余来源的依赖仍有效。移除最后来源后仅撤销自动关联。新增执行范围需明确展示并确认

#### Scenario: 访问级别变化
- **WHEN** 已授权脚本或写入的智能体改为只读
- **THEN** 标明受影响项目和禁用原因，允许定位或移除，禁止静默丢弃或带冲突发布。直接提交不兼容权限时服务端拒绝

#### Scenario: 启用 Codex 即可定制提示词
- **WHEN** 部署仅设置 `[codex]` 的 `enabled = true` 且适配器安装完整
- **THEN** 编辑器 SHALL 开放两种提示词模式，平台定制使用随包提供的工具说明，无需声明版本或档案。

### Requirement: 原生能力优先与平台补充
两种模式 MUST 同等保留部署允许的 CLI 内置技能、用户原生技能和原生工具。平台 MUST 按授权补充缺失能力。

#### Scenario: 切换模式与能力变化
- **WHEN** 同一模型切换模式，或原生搜索可用性发生变化
- **THEN** 切换模式不关闭内置技能，确认原生可用时不重复声明等价平台动作，缺失时仅暴露已授权补充动作，不绕过拒绝

### Requirement: 零绑定创建平台技能
平台工具的技能卡 MUST 支持获授权的 Codex 从空绑定开始创建私有技能，独立校验创作、绑定、发布和执行权限。

#### Scenario: 创建与复用
- **WHEN** 用户授权创作且未绑定任何技能，Codex 通过 MCP 管理草稿并保存
- **THEN** 通过校验与审批后返回私有版本，ready 并显式绑定后 Native 与 Codex 新运行可读取同一版本，未获得脚本执行或共享发布权

#### Scenario: 保存失败与重试
- **WHEN** 审批拒绝、授权撤销、版本冲突或同一请求重试
- **THEN** 不产生重复或越权版本，保留已有可用版本，审计可追溯，撤权后不再允许访问草稿

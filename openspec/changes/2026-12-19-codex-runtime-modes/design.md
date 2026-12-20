# 设计

## 表单、版本与迁移

沿用智能体读写和发布接口。Codex 版本配置接受 `budgets.codex.mode=original|custom` 与原有三项运行限制，角色提示词与资源沿用已有字段，拒绝未知键与旧键（`instruction_mode`）。新建默认 original。编辑器切换模式时隐藏字段只在前端暂存，发布时剔除：original 版本快照不含提示词和平台绑定，执行端无需再判断残留。custom 预填由 Native 参考改写的短模板，拒绝全空提示词。

Alembic 迁移为所有 Codex 智能体版本写入 mode：有平台绑定或非默认角色提示词时写 custom，否则写 original，同时删除旧键。部署级 `[codex].instruction_mode` 删除；保留已有超时、隔离、联网覆盖，按部署策略锁定安全开关。升级说明要求先排空 Codex 在途 Run；残留的旧协议待审批或可恢复 Run 以 `runtime_unavailable` 终止，不重放。删除 legacy（无 `toolbox_v2` 标记与 `dynamic_tools` 技能写桥）和 `instruction_mode` 分支及其测试夹具。

## 部署声明与 CLI 升级

代码不维护 CLI 版本白名单。`[codex]` 新增 `custom_mode`、`isolated_skills`、`steer`、`prompt_profile` 与 `[codex.features]`：运维按所装版本实测后声明，未声明即拒绝对应能力（fail-closed），检测到的版本文本只用于最低门槛（`>= 0.125.0`）和诊断。`custom_mode=true` 要求非空 `prompt_profile`，`strict_isolation=true` 要求 `isolated_skills=true`；`[codex.features]` 整段替换平台默认加固集合，避免新版本改名后继续传旧键。`runtime_capability_unavailable` 的原因（`codex_custom_mode_disabled`、`codex_skills_not_verified`、`codex_prompt_profile`、`codex_prompt_resource`、`codex_global_agents`、`codex_skill_isolation`）纳入落库与界面文案。`nexus_worker.codex_check` 使用真实启动参数（含加固键、严格隔离与自定义覆盖）完成握手，作为人工升级的准入门禁。

## 部署配置分组与语义化功能键

`[codex]` 顶层已同时承载进程、认证、隔离、能力声明和 CLI 加固开关，且 `[codex.features]` 用整表替换布尔值，换版本时容易漏配。整理为按关注点分组、旧键报错迁移：

```toml
[codex]
enabled = false
bin = "codex"
auth = "model_profile"          # model_profile | file | auto
login_source = ""               # 文件登录来源；仅 file/auto 使用
timeout_seconds = 15
network_access = false

[codex.capabilities]
custom_mode = false
isolated_skills = false
steer = false
prompt_profile = ""

[codex.isolation]
enforce = false                 # 原 strict_isolation
write_tenants = []              # 原 skill_write_tenants
native_shell_tenants = []

[codex.feature_keys]
# 平台语义 -> 所装 CLI 的功能键名；空串表示该版本没有此开关
memory = "memories"
host_skill_discovery = "skip_host_skill_discovery"
skill_mcp_install = "skill_mcp_dependency_install"
```

平台固定语义值：`memory=false`、`host_skill_discovery=true`、`skill_mcp_install=false`。维护者只改键名，不再维护布尔表，也不会因漏写某项而静默丢失加固。其余约束保持不变：`capabilities.custom_mode` 要求 `prompt_profile`，`isolation.enforce` 要求 `capabilities.isolated_skills`，`isolation.*_tenants` 的子集与隔离约束照旧。旧键（`codex_bin`、`auth_mode`、`codex_home`、`startup_timeout_seconds`、`strict_isolation`、`skill_write_tenants`、`native_shell_tenants`、`[codex.features]`）出现时配置校验失败并给出替代键；`[codex]` 及子表中的未知键一律拒绝，避免拼写错误静默生效。智能体级 `budgets.codex` 保持 `mode` 与三项限制不变，控制运行快照迁移范围。

## 用户级 CODEX_HOME

路径为 `<workspace_root>/.codex_homes/<tenant_id>/users/<principal_id>/`，位于可写工作区之外，不加入沙箱可写根，`HOME` 指向其中的 `user/`。选择用户级而非会话级的依据与约束：

- **线程存储共享**：同一用户的 rollout 位于同一目录，完整分支直接 `thread/fork`，删除 `copy_session_codex_home`。线程归属仍以 `runtime_session_bindings` 为准，Worker 只 resume/fork 本会话绑定或已授权来源的线程 ID。
- **并发**：同一会话由会话租约串行；同一用户的不同会话可并发，各自写独立 rollout，CLI 自带的 history 锁与状态库处理共享文件。并发失败按协议错误上报，不改写他人线程。
- **凭据**：平台模型模式只经环境变量传密钥，不写 `auth.json`。文件登录模式改为原子替换（临时文件 + rename）并常驻，不再按 Run 独占创建和删除，避免并发 Run 互相冲突。
- **跨智能体共享**：同一用户在原生模式安装的 Codex 原生技能对其所有 Codex 智能体可见，这是用户级语义；平台技能仍按 Run 投射到临时目录，不写入 CODEX_HOME。关闭 CLI 自带记忆功能，避免跨智能体沉淀未审计内容。
- **回收**：删除会话时按绑定的线程 ID 删除对应 rollout；成员移出空间或账号停用时删除整个用户目录。旧会话级目录不迁移，由清理任务删除，对应绑定在下一轮按授权历史种子新建线程。
- **进程复用**：为 4.15 预留以 `(tenant, principal, 配置摘要)` 为键复用 app-server 的可能，仍须满足条件复用要求。

## Worker 与 app-server

Worker 在构造上下文之前解析模式，跳过 Native 目录与常驻记忆拼装，保留身份、预算、授权、附件与取消检查。新建、恢复、分支共用策略。

- **原生**：省略 baseInstructions 和 developerInstructions，不传空串，保留 CLI 默认生成的权限与环境说明。不注册平台 MCP、不投射平台技能。
- **自定义**：组装后的系统提示词只写入 baseInstructions，不写 developerInstructions。设置 `include_permissions_instructions=false`、`include_environment_context=false`、`include_collaboration_mode_instructions=false`，由平台写入一段按实际沙箱和审批策略生成的简短权限说明。`project_doc_max_bytes=0` 屏蔽项目与嵌套 AGENTS.md，平台不在 CODEX_HOME 放置全局 AGENTS.md，启动前确认 CODEX_HOME 中不存在 `AGENTS.md`/`AGENTS.override.md`，存在则拒绝启动。自定义模式仅在部署声明 `custom_mode=true` 时启用，工具说明取 `prompt_profile` 档案；未声明时拒绝并保留原因。不删除工作区文件，模型显式读取按文件权限处理。
- 普通 turn/start 仅提交用户原文和附件。跨 Runtime 续接或线程丢失时按共享契约单独补齐授权历史，禁止回灌旧指令、目录和已撤权资料。
- 策略摘要涵盖模式、有效权限、MCP 声明（含授权工具集合摘要）和技能来源版本。仅提示词变化时，以 resume 携带新 baseInstructions 沿用线程（能力探测确认 CLI 支持覆盖，否则新建线程）；其他项变化时拒绝旧线程和进程复用。轨迹区分平台提交、CLI 实报与未知项，不推断不可见系统内容。

## 自定义系统提示词组装

按固定顺序拼接，单段缺失则省略，总长受预算约束：

1. **角色**：智能体提示词原文。预填模板参考 Native 智能体默认写法，只给身份、目标与回复风格三项示例，不含编码规范。
2. **原生工具说明**：从受支持 CLI 版本的默认基础指令中摘取“Tool Guidelines”等工具段落，改写为不依赖编码场景的表述，以版本化资源文件存放于 Codex 适配器包内。按本轮实际开放的原生工具裁剪：Shell（完整终端时）、apply_patch（可写工作区时）、update_plan。平台工具与技能的参数说明集中在 `toolbox` 声明中，不在提示词里重复。
3. **通用行为**：参考 Native 选取进展说明（`PUBLIC_PROGRESS_HINT`）与渠道语言（`channel:locale`）；有知识库绑定时附可读知识库名称清单（与 Native 知识库目录同源、同授权）。不注入常驻记忆和全量技能目录：记忆走按需工具，技能走 `toolbox` 按需检索与加载。
4. **权限说明**：一至两句描述沙箱、联网与审批，替代 CLI 默认长文。

不摘取 AGENTS.md 规范、代码校验、最终回复中的代码格式等编码段落。CLI 升级时核对工具段落，有差异先更新资源文件并调整 `prompt_profile`。

## MCP 与技能

复用 Worker 的 Run 级 `nexus` 服务、`Toolbox` 和 `AuthorizedToolGateway`，只暴露已适配、已绑定且获授权的增量能力，不重复导出 Shell、文件编辑或规划工具。只有知识库绑定时也可按资源授权提供检索。没有扩展时不启动服务。

- **增强 `toolbox` 参数可读性**：
  - `tools/list` 按本 Run 授权交集动态生成 `toolbox` 的 `description`：每个已授权业务工具占一行紧凑签名（工具名、必填 `*` 与可选参数名及类型/枚举、一句话用途，复用 `tool_guidance`）；若绑定平台技能，仅附受限上限的技能名提示或检索指引，不注入技能正文。常规调用可直接 `action="call"` 一步完成，复杂嵌套参数（如定时规则）再通过 `action="search"` 拉取完整 JSON Schema。
  - 补全 `toolbox` 自身 `inputSchema` 的逐字段 `description`，明确 `search`、`load`、`call` 各自允许与必填的参数，注明写操作应传 `request_id` 保证幂等；按本 Run 授权动态裁剪 `action` 枚举（例如无技能授权时不暴露 `load`）。
  - 区分参数错误与权限错误：参数不符合 `toolbox` 或目标工具 Schema 时，通过 `describe_errors` 返回脱敏的字段级错误提示（含该已授权工具的精简参数要求），帮助模型纠偏；未知工具、未授权资源或租约失效仍返回 `tool_not_allowed`，不泄露未授权元数据。
- **技能加载与受控脚本**：
  - 平台技能继续通过 `toolbox` 的 `search(type="skill")` 与 `load` 按需读取，并在具备隔离挂载时由 `SkillMount` 按 Run 只读投射到 `/skills/<version>`（同名来源互不覆盖，避免技能过多撑爆提示词）。
  - 需平台沙箱的脚本不进入原生挂载目录；仅当本次 Run 存在此类已绑定技能时，在 `nexus` 服务下额外暴露独立的受控工具 `run_skill`，按版本、脚本路径与哈希校验后交由平台沙箱执行。`toolbox.call` 继续严格禁止转发任何脚本或任意命令。
  - 审批、操作标识、错误分类与审计与 Native 共用；模型协议桥只还原本轮已声明名称。撤权或结束时停止相关执行、失效令牌并回收挂载目录。

两种模式使用独立单选卡片。运行限制保存在同一 budgets.codex，超时留空及安全开关未收紧时继承部署。Worker 重验快照，仅将三项白名单覆盖应用于本次执行，不改变租户授权。

# 设计

## 配置取舍

按首次部署设计。下表左列列出当前实现，右列为建议契约。只解析目标字段，未知键、非法组合或重复映射报错，不推断历史配置。

| 当前部署项 | 建议处理 | 理由 |
| --- | --- | --- |
| `enabled` | 保留，默认关闭 | 控制是否启动外部进程 |
| `codex_bin` | 可选 `bin`，默认从 PATH 找 codex | 仅非标准安装需要指定 |
| `auth_mode`、`codex_home` | 默认平台模型；仅文件登录填写 `login_source`，指向受保护的认证来源目录 | 删除自动回退和重复选择，凭据缺失拒绝执行，避免误用其他身份。此路径不决定 CODEX_HOME |
| `startup_timeout_seconds` | 默认 15 秒，移除部署键，智能体可覆盖 | 超时属于运行偏好，1–120 秒 |
| `network_access` | `isolation.allow_command_network`，默认 false | 部署控制上限，表单只能禁用 |
| `strict_isolation` | `isolation.enforce`，默认 false | 部署强制策略，表单只能加强 |
| `skill_write_tenants` | `isolation.write_tenants`，默认空 | 保留技能写入和执行的部署准入，具体操作分别授权 |
| `native_shell_tenants` | 删除 | 不再为平台技能启用 Codex 专属挂载终端，原生命令仍受独立策略约束 |
| `custom_mode`、`prompt_profile` | 合并为 `capabilities.prompt_profile` | 省略即关闭，填写即声明运维已验证该 CLI 与档案。档案不匹配或缺失拒绝执行 |
| `isolated_skills`、`steer` | 放入 `capabilities`，默认 false | 表示验证结论，不能由智能体自行声明 |
| `[codex.features]` | 移除任意布尔表。平台内置加固默认值，键名和值都由适配器维护 | 防止漏配或意外关闭加固 |

## 部署示例

Codex 默认模式最小配置（具备可用 CLI 和已授权的平台模型）：

```toml
[codex]
enabled = true
```

平台定制模式另加以下段落，示例档案仅适用于已实测匹配的部署：

```toml
[codex.capabilities]
prompt_profile = "0.178.0"
```

- 维护者使用 `nexus_worker.codex_check` 核验实际启动参数、握手和档案资源，另行验证项目指令屏蔽与技能隔离。CLI 版本仅用于最低门槛和诊断。不能仅凭检测到版本自动授予能力。
- `isolation.enforce` 要求 `capabilities.isolated_skills`。写入与执行准入名单要求强制隔离，按空间 UUID 校验。智能体自行开启隔离不获得试点资格。
- 适配器固定发送 `memories=false`、`skip_host_skill_discovery=true` 和 `skill_mcp_dependency_install=false`。

## 个人与企业智能体表单

两张模式卡片显示「Codex 默认」和「平台定制」，接口值仍为 `original` 和 `custom`。详见[工具与资源选择](design/tool-selection.md)。

| 位置 | 用户操作 | 生效规则 |
| --- | --- | --- |
| 基本信息 | Codex 默认或平台定制，沿用模型选择 | 未启用、档案不可用时展示原因；已保存但不可用的模式保持回显，禁止静默降级 |
| 平台定制专属 | 编辑必填角色提示词 | 预填简短模板。切回 Codex 默认暂存草稿，保存前提示将清除角色提示词，发布时服务端剔除 |
| 高级设置 | 启动超时，留空恢复默认 | 两种模式共用，显示 15 秒及有效值，越界在字段旁提示 |
| 高级设置 | 严格技能隔离 | 未验证时禁用，强制开启时锁定。说明启动检查及对子智能体、Goals、网页搜索的限制 |
| 高级设置 | 禁止命令联网 | 默认跟随部署。部署禁止时锁定；说明范围限沙箱命令，不代表屏蔽模型或平台工具网络 |

复用 `agent-tools.codex`，返回非敏感能力、默认值、强制限制和不可用原因。部署路径、密钥、租户名单与 CLI 键名不下发。切换模式保留三项限制。高级设置支持恢复继承，锁定值不自动写入智能体。编辑时保留已有显式限制，防止部署变化后意外放宽。

版本仅接受 `budgets.codex` 下的 `mode=original|custom`、`startup_timeout_seconds`、`strict_isolation=true`、`network_access=false`。省略后三项即继承。发布时服务端复核模式、权限和数值，运行时 Worker 对快照应用当前部署上限，能力不足时拒绝并返回可诊断原因。

## 用户级 CODEX_HOME

按[工作区设计](../2026-12-20-codex-workspace-layout/design.md)分配用户级 `.codex/`。

- **线程存储共享**：同一用户的 rollout 位于同一目录，完整分支直接 `thread/fork`，删除 `copy_session_codex_home`。线程归属仍以 `runtime_session_bindings` 为准，Worker 只 resume/fork 本会话绑定或已授权来源的线程 ID。
- **并发**：同一会话由会话租约串行；同一用户的不同会话可并发，各自写独立 rollout，CLI 自带的 history 锁与状态库处理共享文件。并发失败按协议错误上报，不改写他人线程。
- **凭据**：平台模型模式只经环境变量传密钥，不写 `auth.json`。文件登录模式改为原子替换（临时文件 + rename）并常驻，不再按 Run 独占创建和删除，避免并发 Run 互相冲突。
- **跨智能体共享**：同一用户在 Codex 默认模式安装的 Codex 原生技能对其所有 Codex 智能体可见，这是用户级语义；平台技能由 MCP 按运行授权提供，不写入 CODEX_HOME。关闭 CLI 自带记忆功能，避免跨智能体沉淀未审计内容。
- **回收**：删除会话时按绑定的线程 ID 删除对应 rollout；成员移出空间或账号停用时按工作区回收规则清理对应范围。
- **进程复用**：为 4.15 预留以 `(tenant, principal, 配置摘要)` 为键复用 app-server 的可能，仍须满足条件复用要求。

## Worker 与 app-server

Worker 在构造上下文之前解析模式，跳过 Native 目录与常驻记忆拼装，保留身份、预算、授权、附件与取消检查。新建、恢复、分支共用策略。

- **Codex 默认**：省略 baseInstructions 和 developerInstructions，不传空串，保留 CLI 默认生成的权限与环境说明。按授权注册平台 MCP，不投射平台技能。
- **平台定制**：组装后的系统提示词只写入 baseInstructions，不写 developerInstructions。设置 `include_permissions_instructions=false`、`include_environment_context=false`、`include_collaboration_mode_instructions=false`，由平台写入一段按实际沙箱和审批策略生成的简短权限说明。`project_doc_max_bytes=0` 屏蔽项目与嵌套 AGENTS.md，平台不在 CODEX_HOME 放置全局 AGENTS.md，启动前确认 CODEX_HOME 中不存在 `AGENTS.md`/`AGENTS.override.md`，存在则拒绝启动。平台定制模式仅在部署显式声明有效 `capabilities.prompt_profile` 时启用，工具说明取 `prompt_profile` 档案；未声明时拒绝并保留原因。不删除工作区文件，模型显式读取按文件权限处理。
- 普通 turn/start 仅提交用户原文和附件。跨 Runtime 续接或线程丢失时按共享契约单独补齐授权历史，禁止回灌旧指令、目录和已撤权资料。
- 策略摘要涵盖模式、有效权限、MCP 声明（含授权工具集合摘要）和技能来源版本。仅提示词变化时，以 resume 携带新 baseInstructions 沿用线程（能力探测确认 CLI 支持覆盖，否则新建线程）；其他项变化时拒绝旧线程和进程复用。轨迹区分平台提交、CLI 实报与未知项，不推断不可见系统内容。

## 平台定制系统提示词组装

按固定顺序拼接，单段缺失则省略，总长受预算约束：

1. **角色**：智能体提示词原文。预填模板参考 Native 智能体默认写法，只给身份、目标与回复风格三项示例，不含编码规范。
2. **原生工具说明**：从受支持 CLI 版本的默认基础指令中摘取“Tool Guidelines”等工具段落，改写为不依赖编码场景的表述，以版本化资源文件存放于 Codex 适配器包内。按本轮实际开放的原生工具裁剪：Shell（原生命令获准时）、apply_patch（可写工作区时）、update_plan。平台工具与技能的参数说明集中在 `toolbox` 声明中，不在提示词里重复。
3. **通用行为**：参考 Native 选取进展说明（`PUBLIC_PROGRESS_HINT`）与渠道语言（`channel:locale`）；有知识库绑定时附可读知识库名称清单（与 Native 知识库目录同源、同授权）。不注入常驻记忆和全量技能目录：记忆走按需工具，技能走 `toolbox` 按需检索与加载。
4. **权限说明**：一至两句描述沙箱、联网与审批，替代 CLI 默认长文。

不摘取 AGENTS.md 规范、代码校验、最终回复中的代码格式等编码段落。CLI 升级时核对工具段落，有差异先更新资源文件并调整 `capabilities.prompt_profile`。

## MCP 与技能

复用 Worker 的 Run 级 `nexus` 服务、`Toolbox` 和 `AuthorizedToolGateway`，只暴露已适配、已绑定且获授权的增量能力，不重复导出 Shell、文件编辑或规划工具。只有知识库绑定时也可按资源授权提供检索。没有扩展时不启动服务。

- **增强 `toolbox` 参数可读性**：
  - `tools/list` 按本 Run 授权交集动态生成 `toolbox` 的 `description`：每个已授权业务工具占一行紧凑签名（工具名、必填 `*` 与可选参数名及类型/枚举、一句话用途，复用 `tool_guidance`）；若绑定平台技能，仅附受限上限的技能名提示或检索指引，不注入技能正文。常规调用可直接 `action="call"` 一步完成，复杂嵌套参数（如定时规则）再通过 `action="search"` 拉取完整 JSON Schema。
  - 补全 `toolbox` 自身 `inputSchema` 的逐字段 `description`，明确 `search`、`load`、`call` 各自允许与必填的参数，注明写操作应传 `request_id` 保证幂等；按本 Run 授权动态裁剪 `action` 枚举（例如无技能授权时不暴露 `load`）。
  - 区分参数错误与权限错误：参数不符合 `toolbox` 或目标工具 Schema 时，通过 `describe_errors` 返回脱敏的字段级错误提示（含该已授权工具的精简参数要求），帮助模型纠偏；未知工具、未授权资源或租约失效仍返回 `tool_not_allowed`，不泄露未授权元数据。
### 技能调用契约

- `toolbox(action="search", type="skill")` 按权限查找技能。使用 `toolbox(action="load", name, source, version)` 返回正文、版本标识和可读资源清单。同名时必须指定来源。增加可选相对路径 `path`，复用 `read_skill_file`，只返回该授权版本内允许读取的文本资料。校验路径、版本、大小与权限，拒绝越界、脚本源码、二进制与凭据。不得返回宿主路径、解释器或可直接执行的命令。
- 仅在绑定可执行脚本且满足授权时声明独立 MCP 工具 `run_skill`。只接受技能标识、相对脚本路径、参数数组、可选标准输入与超时。服务端按本轮绑定解析来源与版本，歧义拒绝。禁止任意命令、任意环境变量与 `toolbox.call` 转发脚本。
- Native 内部入口与 Codex MCP 入口共用 `store.exec_skill` 和 [平台执行端投影](../2026-12-20-codex-workspace-layout/design.md)。执行前复核租约、主体、版本、脚本摘要、风险、审批和幂等，按智能体档位解析依赖并执行。Codex 保留标准访问、交互任务、部署准入、已验收非 Local 档位及技能脚本策略限制。不满足时不可切换到宿主或 Codex Shell。返回退出码、受限输出、超时状态与获授权的产物引用，记录审计。
- 删除 `SkillMount`、`nx-skills-*`、专用解释器探测及对应启动分支。保留平台 bwrap 后端与原生命令隔离、审批、网络策略。撤权或失租停止相关执行，失效令牌并回收平台视图。执行结果未知时不自动重放。

统一 Codex 提示词模式与授权。工具、技能、知识库使用独立导航，切换提示词保留绑定。两种模式共用 Run 级 MCP 和技能创作审批，发布沿用个人技能分享和投稿审核。删除 CLI 功能键映射配置。

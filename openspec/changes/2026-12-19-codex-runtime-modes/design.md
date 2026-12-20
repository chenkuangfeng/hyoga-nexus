# 设计

## 配置取舍

按首次部署设计。下表左列列出当前实现，右列为建议契约。只解析目标字段，未知键、非法组合或重复映射报错，不推断历史配置。

| 当前部署项 | 建议处理 | 理由 |
| --- | --- | --- |
| `enabled` | 保留，默认关闭 | 控制是否启动外部进程 |
| `codex_bin` | 可选 `bin`，默认从 PATH 找 codex | 仅非标准安装需要指定 |
| `auth_mode`、`codex_home` | 默认平台模型；仅文件登录填写 `login_source`，指向受保护的认证来源目录 | 删除自动回退和重复选择，凭据缺失拒绝执行，避免误用其他身份。此路径不决定 CODEX_HOME |
| `startup_timeout_seconds` | 后端默认 15 秒 | 不在智能体编辑器暴露 |
| `network_access` | `isolation.allow_command_network`，默认 false | 部署统一控制 |
| `strict_isolation` | `isolation.enforce`，默认 false | 部署统一控制 |
| `skill_write_tenants` | `isolation.write_tenants`，默认空 | 保留技能写入和执行的部署准入，具体操作分别授权 |
| `native_shell_tenants` | 删除 | 不再为平台技能启用 Codex 专属挂载终端，原生命令仍受独立策略约束 |
| 提示词模式 | 启用 Codex 后同时可选 | 适配器内置工具说明，缺失时禁止定制模式静默降级 |
| `isolated_skills`、`steer` | 放入 `capabilities`，默认 false | 表示验证结论，不能由智能体自行声明 |
| `[codex.features]` | 移除任意布尔表。平台内置加固默认值，键名和值都由适配器维护 | 防止漏配或意外关闭加固 |

## 部署示例

Codex 默认模式最小配置（具备可用 CLI 和已授权的平台模型）：

```toml
[codex]
enabled = true
```

只需启用 Codex。两种提示词模式同时开放，工具说明由适配器随包提供。

- 维护者使用 `nexus_worker.codex_check` 核验实际启动参数、握手和档案资源，另行验证项目指令屏蔽与技能隔离。CLI 版本仅用于最低门槛和诊断。不能仅凭检测到版本自动授予能力。
- `isolation.enforce` 要求 `capabilities.isolated_skills`。写入与执行准入名单要求强制隔离，按空间 UUID 校验。技能卡不能绕过部署准入。
- 适配器固定发送 `memories=false`、`skip_host_skill_discovery=true` 和 `skill_mcp_dependency_install=false`。

## 个人与企业智能体表单

两张模式卡片显示「Codex 默认」和「平台定制」，接口值仍为 `original` 和 `custom`。详见[工具与资源选择](design/tool-selection.md)。

| 位置 | 用户操作 | 生效规则 |
| --- | --- | --- |
| 基本信息 | Codex 默认或平台定制，沿用模型选择 | 未启用、档案不可用时展示原因；已保存但不可用的模式保持回显，禁止静默降级 |
| 平台定制专属 | 编辑必填角色提示词 | 预填简短模板。切回 Codex 默认暂存草稿，保存前提示将清除角色提示词，发布时服务端剔除 |
复用 `agent-tools.codex` 返回可用性与限制原因。新建只提交 `budgets.codex.mode`。编辑旧版本时服务端从授权基线继承已有合法超时与收紧项，忽略表单缺省造成的删除，允许原值回传，拒绝新增或改写覆盖项并返回字段错误。Worker 继续取更严格策略，切换模式、复制和发布不得放宽旧限制。认证、路径和名单不下发。

保留模型档案、推理强度和有效预算。按实际协议验证累计 Token、活跃时长、上下文和输出限制，明确迭代次数对尝试上限的影响。隐藏未透传的温度、Native 摘要模型、工作记忆、压缩阈值及未生效参数。共用表单往返保留 Native 原值。CLI 自行压缩。

## 用户级 CODEX_HOME

按[工作区设计](../2026-12-20-codex-workspace-layout/design.md)分配用户级 `runtime/.codex/`。CLI 独立管理原生技能，不共享链接。业务 HOME 使用 `workspace/home/`，默认 cwd 为 `workspace/`。

- **线程存储共享**：同一用户的 rollout 位于同一目录，完整分支直接 `thread/fork`，删除 `copy_session_codex_home`。线程归属仍以 `runtime_session_bindings` 为准，Worker 只 resume/fork 本会话绑定或已授权来源的线程 ID。
- **并发**：同一会话由会话租约串行；同一用户的不同会话可并发，各自写独立 rollout，CLI 自带的 history 锁与状态库处理共享文件。并发失败按协议错误上报，不改写他人线程。
- **凭据**：平台模型模式只经环境变量传密钥，不写 `auth.json`。文件登录模式改为原子替换（临时文件 + rename）并常驻，不再按 Run 独占创建和删除，避免并发 Run 互相冲突。
- **跨智能体共享**：同一用户在 Codex 默认模式安装的 Codex 原生技能对其所有 Codex 智能体可见，这是用户级语义；平台技能由 MCP 按运行授权提供，不写入 CODEX_HOME。关闭 CLI 自带记忆功能，避免跨智能体沉淀未审计内容。
- **回收**：删除会话时按绑定的线程 ID 删除对应 rollout；成员移出空间或账号停用时按工作区回收规则清理对应范围。
- **进程复用**：为 4.15 预留以 `(tenant, principal, 配置摘要)` 为键复用 app-server 的可能，仍须满足条件复用要求。

## Worker 与 app-server

Worker 在构造上下文之前解析模式，跳过 Native 目录与常驻记忆拼装，保留身份、预算、授权、附件与取消检查。新建、恢复、分支共用策略。

- **Codex 默认**：省略 baseInstructions 和 developerInstructions，不传空串，保留 CLI 默认生成的权限与环境说明。按授权注册平台 MCP，不投射平台技能。
- **平台定制**：组装后的系统提示词只写入 baseInstructions，不写 developerInstructions。设置 `include_permissions_instructions=false`、`include_environment_context=false`、`include_collaboration_mode_instructions=false`，由平台写入一段按实际沙箱和审批策略生成的简短权限说明。`project_doc_max_bytes=0` 屏蔽项目与嵌套 AGENTS.md，平台不在 CODEX_HOME 放置全局 AGENTS.md，启动前确认 CODEX_HOME 中不存在 `AGENTS.md`/`AGENTS.override.md`，存在则拒绝启动。平台定制使用适配器内置的工具说明。不删除工作区文件，模型显式读取按文件权限处理。
- 普通 turn/start 仅提交用户原文和附件。跨 Runtime 续接或线程丢失时按共享契约单独补齐授权历史，禁止回灌旧指令、目录和已撤权资料。
- 策略摘要涵盖[项目指令来源与摘要](../2026-12-20-codex-workspace-layout/design.md#项目指令)、模式、有效权限、MCP 声明（含授权工具集合摘要）和技能来源版本。仅提示词变化时，以 resume 携带新 baseInstructions 沿用线程（能力探测确认 CLI 支持覆盖，否则新建线程）；其他项变化时拒绝旧线程和进程复用。轨迹区分平台提交、CLI 实报与未知项，不推断不可见系统内容。

## 平台定制系统提示词组装

按固定顺序拼接，单段缺失则省略，总长受预算约束：

1. **角色**：智能体提示词原文。预填模板参考 Native 智能体默认写法，只给身份、目标与回复风格三项示例，不含编码规范。
2. **原生工具说明**：从受支持 CLI 版本的默认基础指令中摘取“Tool Guidelines”等工具段落，改写为不依赖编码场景的表述，以版本化资源文件存放于 Codex 适配器包内。按本轮实际开放的原生工具裁剪：Shell（原生命令获准时）、apply_patch（可写工作区时）、update_plan。平台工具与技能的参数说明集中在 `toolbox` 声明中，不在提示词里重复。
3. **通用行为**：参考 Native 选取进展说明（`PUBLIC_PROGRESS_HINT`）与渠道语言（`channel:locale`）；有知识库绑定时附可读知识库名称清单（与 Native 知识库目录同源、同授权）。不注入常驻记忆和全量技能目录：记忆走按需工具，技能走 `toolbox` 按需检索与加载。
4. **工作空间** 用当前目录 `.` 表达用户共享业务根，并说明用户请求创建的文件默认写在这里；会话输出目录按实际路径生成相对路径，仅用于用户明确要求导出或下载的文件。自动化仅描述输出权限，不暴露宿主绝对路径。
5. **权限说明**：一至两句描述沙箱、联网与审批，替代 CLI 默认长文。命名权限档位同时只读放行 CLI 自身可执行文件与同目录辅助程序，避免安装在用户主目录时沙箱内无法重建命令进程；不放行整个主目录。

不摘取 AGENTS.md 规范、代码校验、最终回复中的代码格式等编码段落。CLI 升级时核对工具段落，有差异先更新资源文件。

## MCP 与技能

见[平台工具、创作与技能调用契约](design/tool-selection.md#mcp-与技能)。

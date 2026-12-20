# Codex 轨迹、受控技能与智能体配置

## Codex 轨迹装配

Worker 向转换桥传入当前运行的存储、回合、模型窗口与已有用量，向适配器提供桥接记录数。直连工具快照只声明平台可确认的原生工具与 `nexus` MCP 入口，不推断未注入的系统内容。只读模式省略文件修改工具。快照用于检查，不参与授权，也不包含模型或 MCP 的鉴权请求头。

### Codex 两种模式

Worker 在构造上下文之前解析 `budgets.codex.mode`，两种模式都不拼装 Native 技能目录与常驻记忆，保留身份、预算、授权、附件与取消检查。

- **原生（`original`）**：省略 `baseInstructions` 与 `developerInstructions`，不注册平台 MCP、不投射平台技能，由 CLI 自动发现工作区 AGENTS.md。
- **自定义（`custom`）**：组装后的系统提示词只写入 `baseInstructions`，不写 `developerInstructions`。设置 `include_permissions_instructions=false`、`include_environment_context=false`、`include_collaboration_mode_instructions=false` 与 `project_doc_max_bytes=0`，由平台写入简短权限说明并屏蔽项目、嵌套 AGENTS.md。启动前确认用户级 `CODEX_HOME` 中不存在全局 `AGENTS.md`/`AGENTS.override.md`。自定义模式由部署 `[codex].custom_mode` 放行，工具说明取 `prompt_profile` 指定的档案；未声明时拒绝并保留原因。`[codex.features]` 的加固开关按所装 CLI 版本维护，自检用真实启动参数验证。
- 模式、有效权限、MCP 声明、技能来源版本和沙箱覆盖计入线程策略摘要。仅角色、语言或知识库名称变化时，以 `thread/resume` 携带新的 `baseInstructions` 沿用线程；其他项变化时拒绝旧线程。

### Codex 用户级状态目录

同一用户的会话共享 `<workspace_root>/.codex_homes/<tenant>/users/<principal>`，`HOME` 指向其中 `user/`。线程归属仍以 `runtime_session_bindings` 为准，Worker 只恢复或分支本会话绑定或已授权来源的线程。平台模型模式只经环境变量传密钥；文件登录以临时文件加 `rename` 原子替换并常驻，任一 Run 结束不删除其他 Run 的凭据。删除会话按绑定线程删除 rollout，移除成员删除整个用户目录；升级前的会话级目录由 `codex.cleanup` 后台任务清理。

自定义系统提示词按固定顺序拼接：角色提示词、按本轮开放原生工具裁剪的工具说明（版本化资源位于适配器包内）、进展说明与渠道语言、可读知识库名称、简短权限说明。工具与技能参数集中在 `toolbox` 声明中，不注入全量技能目录。

### Codex 受控技能

Worker 为每个 Run 启动带短期随机凭据的回环 HTTP 服务。CLI 的 `nexus.toolbox` 只暴露 search、load 和 call，并按本轮授权动态生成紧凑参数签名与动作枚举。参数不符合 Schema 时返回脱敏字段级提示；未知工具、未授权资源或租约失效返回 `tool_not_allowed`。定时任务管理、记忆草稿和技能导入使用逐次审批。

需要平台沙箱的技能脚本不进入原生挂载目录，仅在存在此类已绑定技能时另暴露独立的 `run_skill` 工具，按版本、脚本路径与哈希校验后交由平台沙箱执行。`toolbox.call` 禁止转发脚本或任意命令。

`codex_mount.py` 为完整终端试点建立独立 Linux 挂载和进程命名空间。Worker 校验文件哈希并在挂载外完成快照后原子发布，只投射纯文本与允许在原生环境执行的脚本。网络由 CLI 沙箱限制，禁止终端提权。运行退出后清理临时目录。

`skill.import` 只读指定工作区相对目录。通过目录描述符、nofollow 和文件数量、大小限制拒绝链接与越界，扫描后提交独立的个人草稿审批。导入获准且有保存权限时自动提交同一份个人技能，复核导入文件摘要、授权和基线。未授权保存时保留草稿。配置见[部署说明](../../../../configs/README.md)。

### Codex 智能体配置

智能体在 `budgets.codex` 中保存模式与可选运行限制。Worker 重验运行快照，合并启动超时及收紧后的隔离、联网设置。创作工具和完整终端授权仍按部署策略判断。原生模式发布时平台已剔除提示词与绑定，Worker 无需再判断残留字段。

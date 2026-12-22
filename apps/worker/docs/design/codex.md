# Codex 轨迹、受控技能与智能体配置

## Codex 轨迹装配

Worker 向转换桥传入当前运行的存储、回合、模型窗口与已有用量，向适配器提供桥接记录数。直连工具快照只声明平台可确认的原生工具与 `nexus` MCP 入口，不推断未注入的系统内容。只读模式省略文件修改工具。快照用于检查，不参与授权，也不包含模型或 MCP 的鉴权请求头。

### Codex 两种模式

Worker 在构造上下文之前解析 `budgets.codex.mode`，两种模式都不拼装 Native 技能目录与常驻记忆，保留身份、预算、授权、附件与取消检查。

- **Codex 默认（`original`）**：省略 `baseInstructions` 与 `developerInstructions`，按授权注册平台 MCP，不投射平台技能，由 CLI 自动发现工作区 AGENTS.md。
- **平台定制（`custom`）**：组装后的系统提示词只写入 `baseInstructions`，不写 `developerInstructions`。设置 `include_permissions_instructions=false`、`include_environment_context=false`、`include_collaboration_mode_instructions=false` 与 `project_doc_max_bytes=0`，保留 CLI 内置技能，模型桥将系统说明中的技能根路径替换为 `$CODEX_HOME/skills`，由平台写入简短权限说明并屏蔽项目、嵌套 AGENTS.md。启动前确认用户级 `CODEX_HOME` 中不存在全局 `AGENTS.md`/`AGENTS.override.md`。平台定制使用适配器内置的工具说明。加固键名和值由适配器统一维护，自检用真实启动参数验证。
- 模式、有效权限、MCP 声明、技能来源版本和沙箱覆盖计入线程策略摘要。仅角色、语言或知识库名称变化时，以 `thread/resume` 携带新的 `baseInstructions` 沿用线程；其他项变化时拒绝旧线程。

### Codex 用户级状态目录

用户根为 `tenants/<tenant>/users/<user>/`。`runtime/.codex/` 保存 CLI 状态。Native 与 Codex 共用 `workspace/`，支持 `project/` 和自定义目录。受管子目录包括 `home/`、`data/`、`skills/`、`tmp/` 和 `sessions/<session>/outputs/`。

默认模式和 Native 首次加载根项目规范或内容改变时需要用户确认。仅记录确认摘要，自动化不能代为确认。Codex 必须回报命名权限配置 `nexus`，否则终止执行。 线程恢复必须匹配平台绑定，分支直接调用 thread/fork。

平台定制系统提示词按固定顺序拼接：角色提示词、按本轮开放原生工具裁剪的工具说明（版本化资源位于适配器包内）、进展说明与渠道语言、可读知识库名称、工作区与权限说明。普通运行以 `.` 表示共享用户工作目录，用户请求创建的文件默认写在这里；会话输出目录只用于用户明确要求导出或下载的文件，交付路径由实际输出目录相对 cwd 计算。自动化仅说明获准的会话输出，不写宿主绝对路径。工具与技能参数集中在 `toolbox` 声明中，不注入全量技能目录。命名权限档位只读放行 CLI 实际可执行文件与同目录辅助程序，使命令进程能在沙箱内重新执行自身，不放行整个用户主目录。

### Codex 受控技能

Worker 为每个 Run 启动带短期随机凭据的回环 HTTP 服务。CLI 的 `nexus.toolbox` 只暴露 search、load 和 call，并按本轮授权动态生成紧凑参数签名与动作枚举。参数不符合 Schema 时返回脱敏字段级提示；未知工具、未授权资源或租约失效返回 `tool_not_allowed`。定时任务管理、记忆草稿和技能导入使用逐次审批。

需要平台沙箱的技能脚本不进入原生挂载目录，仅在存在此类已绑定技能时另暴露独立的 `run_skill` 工具，按版本、脚本路径与哈希校验后交由平台沙箱执行。`toolbox.call` 禁止转发脚本或任意命令。

`toolbox.load` 可按 path 读取授权清单中的参考文本。技能目录、草稿和依赖不挂入 CLI。系统技能缓存在 `runtime/skills/`，空间技能缓存在 `tenants/<tenant>/skills/`，私有技能保存在所属用户的 `workspace/skills/`。平台执行端按授权创建 `runtime/skill_views/<execution_id>/` 临时视图，脚本数据与临时文件分别使用 `data/skills/<skill_id>/` 和 `data/tmp/<execution_id>/`。

`skill.import` 只读指定工作区相对目录。通过目录描述符、nofollow 和文件数量、大小限制拒绝链接与越界，扫描后提交独立的个人草稿审批。导入获准且有保存权限时自动提交同一份个人技能，复核导入文件摘要、授权和基线。未授权保存时保留草稿。配置见[部署说明](../../../../configs/README.md)。

### Codex 智能体配置

智能体在 `budgets.codex` 中保存模式并兼容已有运行限制。Worker 重验运行快照，合并启动超时及收紧后的隔离、联网设置。创作工具和脚本授权仍按部署策略判断。默认模式只清除角色提示词，两种模式按同一授权策略接入 MCP。

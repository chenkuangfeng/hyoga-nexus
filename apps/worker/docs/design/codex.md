# Codex 轨迹、受控技能与智能体配置

## Codex 轨迹装配

Worker 向转换桥传入运行存储、回合、模型窗口与用量。直连快照只声明本轮实际注册的 Nexus MCP 工具，原生工具调用按事件记录，未观测到的沙箱状态标为未知。快照不参与授权，不保存凭据。

### Codex 两种模式

Worker 按已发布的 `budgets.codex.mode` 选择指令来源。接口、预热和执行共用授权边界，工具可用性与是否预载资料分别判定。

- **Codex 默认（`original`）**：省略 `baseInstructions` 与 `developerInstructions`，按授权注册平台 MCP，不投射平台技能，由 CLI 自动发现工作区 AGENTS.md。
- **客户定制（`custom`）** 仅传 `baseInstructions`，复用 Native 上下文提供器，按实际授权目录输出业务指令。两种模式都保留 CLI 环境、权限、协作及项目指令。详见[指令组装](../../../../packages/runtimes/docs/design/codex.md#codex-指令与两种模式)。
- 模式、有效权限、MCP 声明、技能来源版本和沙箱覆盖计入线程策略摘要。仅角色、语言或知识库名称变化时，以 `thread/resume` 携带新的 `baseInstructions` 沿用线程；其他项变化时拒绝旧线程。

### Codex 用户级状态目录

用户根为 `tenants/<tenant>/users/<user>/`，其下分离纯用户业务目录 `workspace/` 与内部运行态目录 `runtime/`。`runtime/.codex/` 保存 CLI 状态，`runtime/home/` 作为 CLI 进程 `$HOME`，`runtime/sessions/<session>/outputs/` 保存会话导出产物。Native 与 Codex 共用 `workspace/`，支持 `projects/`、`data/`、`uploads/` 和自定义目录；旧版遗留在 `workspace/` 下的受管目录名（`home/`、`skills/`、`tmp/`、`sessions/`）仍由权限配置禁止模型写入。

两种 Codex 模式和 Native 首次加载根项目规范或内容改变时需要用户确认。仅记录确认摘要，自动化不能代为确认。Codex 必须回报命名权限配置 `nexus`，否则终止执行。 线程恢复必须匹配平台绑定，分支直接调用 thread/fork。

用户级和工作区指令按摘要校验，变化后重建线程。若用户或项目配置已占用 `nexus` 服务名，拒绝混合配置。命名权限档位只读放行 CLI 的安装路径。独立执行环境尚未完成隔离验收，继续使用 CLI 权限档位保护托管目录，保留只读、联网、宿主技能发现与原生记忆限制。

### Codex 受控技能

Worker 为每个 Run 启动带短期随机凭据的回环 HTTP 服务。CLI 的 `nexus.toolbox` 只暴露 search、load 和 call，并按本轮授权动态生成紧凑参数签名与动作枚举。参数不符合 Schema 时返回脱敏字段级提示；未知工具、未授权资源或租约失效返回 `tool_not_allowed`。定时任务管理、记忆草稿和技能导入使用逐次审批。

需要平台沙箱的技能脚本不进入原生挂载目录，仅在存在此类已绑定技能时另暴露独立的 `run_skill` 工具，按版本、脚本路径与哈希校验后交由平台沙箱执行。`toolbox.call` 禁止转发脚本或任意命令。

`toolbox.load` 可按 path 读取授权清单中的参考文本。技能目录、草稿和依赖不挂入 CLI。系统技能缓存在 `runtime/skills/`，空间技能缓存在 `tenants/<tenant>/skills/`，私有技能保存在所属用户的 `workspace/skills/`。平台执行端按授权创建 `runtime/skill_views/<execution_id>/` 临时视图，脚本数据与临时文件分别使用 `data/skills/<skill_id>/` 和 `data/tmp/<execution_id>/`。

`skill.import` 只读指定工作区相对目录。通过目录描述符、nofollow 和文件数量、大小限制拒绝链接与越界，扫描后提交独立的个人草稿审批。导入获准且有保存权限时自动提交同一份个人技能，复核导入文件摘要、授权和基线。未授权保存时保留草稿。配置见[部署说明](../../../../configs/README.md)。

### Codex 智能体配置

智能体在 `budgets.codex` 中保存模式并兼容已有运行限制。Worker 重验运行快照，合并启动超时及收紧后的隔离、联网设置。创作工具和脚本授权仍按部署策略判断。默认模式只清除角色提示词，两种模式按同一授权策略接入 MCP。

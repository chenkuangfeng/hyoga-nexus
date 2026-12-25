# Codex 轨迹、受控技能与智能体配置

## Codex 轨迹装配

Worker 向转换桥传入运行存储、回合、模型窗口与用量。直连快照只声明本轮实际注册的 Nexus MCP 工具，原生工具调用按事件记录，未观测到的沙箱状态标为未知。快照不参与授权，不保存凭据。

### Codex 两种模式

Worker 按已发布的 `budgets.codex.mode` 选择指令来源。接口、预热和执行共用授权边界，工具可用性与是否预载资料分别判定。

- **Codex 默认（`original`）**：省略 `baseInstructions` 与 `developerInstructions`，按授权注册平台 MCP，不投射平台技能，由 CLI 自动发现工作区 AGENTS.md。
- **客户定制（`custom`）** 仅传 `baseInstructions`，复用 Native 上下文提供器，按实际授权目录输出业务指令。两种模式都保留 CLI 环境、权限、协作及项目指令。详见[指令组装](../../../../packages/runtimes/docs/design/codex.md#codex-指令与两种模式)。
- 模式、有效权限、MCP 声明、技能来源版本和沙箱覆盖计入线程策略摘要。仅角色、语言或知识库名称变化时，以 `thread/resume` 携带新的 `baseInstructions` 沿用线程；其他项变化时拒绝旧线程。

### Codex 用户级状态目录

用户根为 `tenants/<tenant>/users/<user>/`，其下分离纯用户业务目录 `workspace/` 与内部运行态目录 `runtime/`。`runtime/.codex/` 保存 CLI 状态，`runtime/home/` 作为 CLI 进程 `$HOME`，`runtime/sessions/<session>/outputs/` 保存会话导出产物。Native 与 Codex 共用 `workspace/`，支持 `projects/`、`data/`、`uploads/` 和自定义目录；命名权限档位只按白名单放行当前 `workspace/`、`outputs/` 与只读 CLI 路径，不再为旧版目录生成 `deny` 规则。

两种 Codex 模式和 Native 首次加载根项目规范或内容改变时需要用户确认。仅记录确认摘要，自动化不能代为确认。Codex 必须回报命名权限配置 `nexus`，否则终止执行。 线程恢复必须匹配平台绑定，分支直接调用 thread/fork。

用户级和工作区指令按摘要校验，变化后重建线程。若用户或项目配置已占用 `nexus` 服务名，拒绝混合配置。命名权限档位只读放行 CLI 的安装路径。独立执行环境尚未完成隔离验收，继续使用 CLI 权限档位保护托管目录，保留只读、联网、宿主技能发现与原生记忆限制。

### Codex 受控技能

Worker 为每个 Run 启动带短期随机凭据的回环 HTTP 服务。CLI 的 `nexus.toolbox` 只暴露 search、load 和 call，并按本轮授权动态生成紧凑参数签名与动作枚举。参数不符合 Schema 时返回脱敏字段级提示；未知工具、未授权资源或租约失效返回 `tool_not_allowed`。定时任务管理使用逐次审批；记忆草稿提交（与 Native 一致）及技能草稿管理、导入同步、保存与回滚免人工审批。Codex 原生工具与用户级 `runtime/.codex/skills` / 工作区 `.agents/skills` 在多用户目录隔离边界内按官方默认运行，两种模式均不预载平台 `skills:catalog`，统一经 `toolbox` 按需读取已绑定平台技能。

需要平台沙箱的技能脚本不进入原生挂载目录，仅在存在此类已绑定技能时另暴露独立的 `run_skill` 工具，按版本、脚本路径与哈希校验后交由平台沙箱执行。`toolbox.call` 禁止转发脚本或任意命令。

`toolbox.load` 可按 path 读取授权清单中的参考文本。技能版本缓存与依赖不挂入 CLI；个人技能草稿统一保存在 `workspace/skill-drafts/<name>/`（并注入 `$NEXUS_SKILL_DRAFTS_DIR`），Native 与 Codex 跨会话共享，保存或删除后自动清理草稿目录。系统技能缓存在 `runtime/skills/`，空间技能缓存在 `tenants/<tenant>/skills/`，私有技能保存在所属用户的 `runtime/skills/`。平台执行端按授权创建 `runtime/skill_views/<execution_id>/` 临时视图，脚本数据与临时文件分别使用 `workspace/data/skills/<skill_id>/` 和 `runtime/tmp/runs/<execution_id>/`。

`skill.import` 支持传入 `name`（依次自动查找 `skill-drafts/<name>/`、`.agents/skills/<name>/` 与 `.codex/skills/<name>/`）或显式目录 `path`（支持 `.agents/skills/<name>`、`.codex/skills/<name>` 与普通工作区相对路径），通过目录描述符、`O_NOFOLLOW` 和附件白名单（含 `references/`、`refs/`、`scripts/`、`assets/`、`templates/`，自动忽略 `__pycache__`、隐藏文件与官方展示元数据 `agents/openai.yaml`）拒绝链接与越界。同步同时支持新建草稿、覆盖更新已有草稿与迭代已有私有技能新版本，从官方技能目录导入保存后保留原目录作为可编辑副本；可选 `save=false` 仅同步并返回扫描与 Lint 结果，默认 `save=true` 且有保存权限时免审批直接提交新版本。Codex 直接调用 `save_skill(name)` 也会自动同步 `skill-drafts/<name>/` 中的磁盘改动。配置见[部署说明](../../../../configs/README.md)。

### Codex 智能体配置

智能体在 `budgets.codex` 中保存模式并兼容已有运行限制。Worker 重验运行快照，合并启动超时及收紧后的隔离、联网设置。启用 `[codex].enabled = true` 即默认向所有空间开放技能创作与脚本工具。默认模式只清除角色提示词，两种模式按同一授权策略接入 MCP。

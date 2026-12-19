# 规格：工作区目录与按智能体隔离私有技能

## Requirements

### Requirement: 工作区顶层与业务目录布局
`<workspace_root>`（默认 `data/workspaces`）MUST 按以下三层顶层目录组织：
- `runtime/`：部署级基础设施（`skill_envs/<profile>/`、`staging/<version_id>/`、`locks/`、`policies/<profile>.json`、`profiles.json`、`quota_projects.json`、`acceptance[-<profile>].json`）。
- `artifacts/`：已登记的可下载交付物归档。
- `tenants/<tenant_dir>/agents/<agent_dir>/users/<user_dir>/`：按空间 → 智能体 → 成员逐级隔离的业务工作区，包含按需创建的 `home/`、`data/`（含 `tmp/`）、`skills/`（含 `drafts/`）与 `sessions/<session_dir>/{workspace,outputs}`。

### Requirement: 持久化目录映射
- `tenants`、`agents`、`users` MUST 各自持久化稳定的纯名称 `workspace_dir_name`（不含 UUID 后缀），同一作用域下重名时自动追加 `-2`、`-3` 序号并受数据库唯一约束保护。
- `sessions` MUST 持久化稳定的 `workspace_dir_name`，格式为 `<sanitized_title>-<session_id>`（规范化后的会话标题拼接完整会话 UUID；标题为空、非法或命中保留名时标题部分回退为 `session`），总长度不超过 120 字符并受数据库唯一约束保护。
- 名称规范化规则 MUST 清理非法路径字符、路径穿越段与跨平台保留名。
- 对象创建并分配目录名后保持稳定，后续修改显示名称或会话标题不重命名既有目录，确保运行中的挂载与持久数据不中断。

### Requirement: 会话目录懒创建与空目录清理
- 纯对话或未执行文件写入、终端命令、产物输出、技能投影的 Run MUST NOT 在 `sessions/` 下创建目录。
- `HostFileStore`、`SandboxManager` 与各执行后端 MUST 在首次实际写入、命令执行或技能投影时才按需创建对应子目录；读取不存在的 `/workspace` 或 `/outputs` 返回空列表或文件不存在。
- Run 结束并完成产物登记后，MUST 清理空的 `outputs/`、`workspace/`、`<session_dir>/` 以及空的 `sessions/` 目录。

### Requirement: 私有技能与草稿按空间、智能体与用户隔离
- 私有技能（`skills.owner_user_id IS NOT NULL`）与草稿（`skill_drafts`）MUST 绑定 `agent_id`。
- 唯一性约束：私有技能在 `(tenant_id, agent_id, owner_user_id, name)` 内唯一；私有草稿以 `(tenant_id, agent_id, owner_user_id, name)` 为主键。
- 对话中的 `manage_skill`、`save_skill`、`rollback_skill`、`load_skill`、`read_skill_file`、`run_skill`、`search_skills` 与会话技能索引 MUST 仅操作和暴露当前会话所属 `agent_id` 下的本人私有技能。
- 不同智能体之间同一用户的私有技能互不可见、互不冲突；私有技能仍不可与内置技能或本空间技能库同名。
- `/tenants/{tenant_id}/my-skills*`、`/my-skill-drafts/{name}` 与共享投稿接口 MUST 支持按 `agent_id` 定位和展示所属智能体。

### Requirement: 技能保存投射与加载一致性
- `save_skill` 保存为 `ready` 状态的私有技能版本后，Worker MUST 在清理 `skills/drafts/<name>/` 草稿镜像的同时将该版本只读投射到 `tenants/<tenant>/agents/<agent>/users/<user>/skills/<name>@<hash前12位>/`。
- `save_skill`（非未变更）与 `rollback_skill` 成功后，MUST 失效当前会话的技能快照与当前用户的会话预热缓存，使后续 Run 立即感知最新技能版本。
- Native 的 `load_skill` MUST 返回正文、版本根标识和该版本全部文本资源路径清单，MUST NOT 在加载时向通用终端投射技能目录或改写 `${NEXUS_SKILL_DIR}`；脚本运行仍按版本只读投射到执行环境。
- 当调用者本人在当前智能体下的私有技能处于 `installing` 或 `failed` 状态时，`load_skill` / `read_skill_file` / `run_skill` MUST 返回明确状态错误码（`skill_installing` / `skill_build_failed`）而非吞为通用 `tool_failed`。

### Requirement: 技能草稿区 `/drafts` 独立挂载与双向同步
- 沙箱与文件工具 MUST 暴露 `/drafts` 可写虚拟根目录，映射到 `tenants/<tenant>/agents/<agent>/users/<user>/skills/drafts/`；`/skills` 保持只读挂载。
- Docker、bwrap 与 Local 执行后端 MUST 支持在 `/drafts/<name>/` 中读写与调试技能脚本，并通过环境变量 `NEXUS_SKILL_DRAFTS_DIR` 暴露草稿根目录；会话结束的空目录回收 MUST NOT 删除 `skills/drafts/`。
- 新建技能草稿 MUST 直接在 `/drafts/<name>/` 编写，修改已有私有技能 MUST 从已保存技能复制到 `/drafts/<name>/` 进行（`manage_skill(action="view", name=...)` 自动拷贝并输出草稿目录路径，亦支持在 `/drafts/<name>/` 直接编辑）。
- `manage_skill` 与 `save_skill` MUST 在执行前自动读取并校验 `/drafts/<name>/` 的磁盘改动并同步至数据库草稿，忽略运行期缓存（`__pycache__`、`*.pyc`、隐藏临时文件），保存仍完整执行安全扫描、审批与版本发布流程。

### Requirement: 技能工作区独立于执行环境与终端工具组
- 技能草稿同步（`skills/drafts/<name>/`）与已保存版本落盘（`skills/<name>@<hash前12位>/`）MUST 通过轻量的 `SkillWorkspace` 直接操作 `<workspace_root>/tenants/<tenant>/agents/<agent>/users/<user>/skills/`，不依赖通用终端/文件工具组开关，也不依赖容器沙箱或 `[sandbox].enabled`。
- 只有执行命令、文件工具、运行技能脚本（`run_skill`）或构建依赖环境时才依赖智能体选定的执行环境档位（可以是 `local`、`docker`、`bwrap`、`ssh` 或 `managed`）。
- 无执行环境会话时，`load_skill` 与 `save_skill` 仍 MUST 将带附属文件的技能版本落盘至 `SkillWorkspace`，同时不向模型泄露宿主机路径。

### Requirement: 自定义技能草稿支持依赖清单并构建独立环境
- 私有技能草稿（`manage_skill` 与 `/drafts/<name>/` 双向同步）MUST 允许根目录依赖清单 `requirements.txt`、`package.json` 与 `package-lock.json`，同时继续拒绝其他非白名单根目录文件。
- 发布含 `requirements.txt` / `package.json` 的自定义技能时，MUST 执行清单预检（`requirements.txt` 禁止 `-e`/`-r`/`--index-url`/URL，`package.json` 须为合法 JSON 对象），并通过既有后台构建流水线在 `runtime/skill_envs/<profile>/` 中构建该技能版本独立的虚拟环境。

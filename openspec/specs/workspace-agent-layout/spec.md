# 用户工作区与私有技能授权

## Purpose

以空间内的用户根组织工作文件、会话和持久数据。技能访问以数据库授权为准，物理目录不按智能体划分。两种运行时共用稳定的用户目录、会话路径与产物登记规则。

## Requirements

### Requirement: 工作区顶层与业务目录布局
`<workspace_root>`（默认 `data/workspaces`）MUST 按以下三层顶层目录组织：
- `runtime/`：部署级基础设施（`skill_envs/<profile>/`、`staging/<version_id>/`、`locks/`、`policies/<profile>.json`、`profiles.json`、`quota_projects.json`、`acceptance[-<profile>].json`）。
- `artifacts/`：已登记的可下载交付物归档。
- 用户根为 `tenants/<tenant>/users/<user>/`。`runtime/.codex/` 保存 CLI 状态。Native 与 Codex 共用 `workspace/`，支持 `project/`、`data/`（可直接读写编辑并自由组织自定义子目录）和其他自定义目录。受管子目录包括 `home/`、`skills/`、`tmp/` 和 `sessions/<session>/outputs/`。

#### Scenario: Native 工作空间上下文
- **WHEN** Native 开放工作区工具
- **THEN** 系统上下文 MUST 说明用户共享的 `/workspace`、可编辑并支持自定义子目录的 `/workspace/data`、会话交付目录 `/outputs` 和实际授权边界，不能暗示拥有未开放的工具或权限，且不注入工作区 `AGENTS.md` 项目规则。

#### Scenario: 旧目录仍保留在用户根
- **WHEN** 用户根存在旧版运行状态或业务目录
- **THEN** Native 和 Codex MUST 只使用新布局，保留旧文件，不因旧目录存在拒绝启动。目标根被链接重定向时拒绝执行。

#### Scenario: 空根首次执行
- **WHEN** 同一用户启动不同智能体
- **THEN** 共用用户级 CLI 状态、home 和 data，按绑定恢复会话，工作文件共享，草稿镜像与产物按会话隔离。

### Requirement: 持久化目录映射
- `tenants`、`users` MUST 各自持久化稳定的纯名称 `workspace_dir_name`（不含 UUID 后缀），同一作用域下重名时自动追加 `-2`、`-3` 序号并受数据库唯一约束保护。
- `sessions` MUST 持久化稳定的 `workspace_dir_name`，格式为 `<sanitized_title>-<session_id>`（规范化后的会话标题拼接完整会话 UUID；标题为空、非法或命中保留名时标题部分回退为 `session`），总长度不超过 120 字符并受数据库唯一约束保护。
- 名称规范化规则 MUST 清理非法路径字符、路径穿越段与跨平台保留名。
- 对象创建并分配目录名后保持稳定，后续修改显示名称或会话标题不重命名既有目录，确保运行中的挂载与持久数据不中断。

#### Scenario: 同名成员首次使用工作区后改名
- **WHEN** 同名成员首次使用工作区后改名
- **THEN** 首次分配不同目录，改名后继续使用已保存的映射。

### Requirement: 会话目录懒创建与空目录清理
- 纯对话 MUST NOT 留下空会话目录。Codex 启动需要的会话输出目录在运行结束后按内容清理。
- `HostFileStore`、`SandboxManager` 与各执行后端 MUST 在首次实际写入、命令执行或技能投影时才按需创建对应子目录；读取不存在的 `/workspace` 或 `/outputs` 返回空列表或文件不存在。
- Run 结束并完成产物登记后，MUST 清理空的 `outputs/`、`workspace/`、`<session_dir>/` 以及空的 `sessions/` 目录。

#### Scenario: 会话未写入文件且执行已结束
- **WHEN** 会话未写入文件且执行已结束
- **THEN** 保留用户持久数据，只移除会话的空目录。

### Requirement: 私有技能与草稿按空间、智能体与用户隔离
私有技能 MUST 按 `(tenant_id, agent_id, owner_user_id, name)` 唯一标识。新草稿的 `draft_id` 默认为空串（跨会话共享同一智能体下的同名草稿），历史非空 `draft_id` 草稿仍兼容按显式 ID 选择。所有会话技能操作和索引只允许当前智能体下的本人私有技能，禁止与系统、空间技能重名。个人技能、草稿及投稿接口按 `agent_id` 定位和展示归属。

#### Scenario: 两个智能体使用同名私有技能
- **WHEN** 两个智能体使用同名私有技能
- **THEN** 按归属和绑定选择版本，不使用磁盘路径授予读取权限。

### Requirement: 技能保存投射与加载一致性
Worker MUST 将 ready 私有版本只读发布到用户根的 `workspace/skills/<name>@<hash12>/`，清理当前草稿。保存变更或回滚后失效会话快照和用户预热缓存。Native 加载仅返回正文、版本标识和文本清单，禁止改写技能环境或投射到通用终端。加载、读文件和执行在安装中或构建失败时分别返回 `skill_installing` 或 `skill_build_failed`。

#### Scenario: 保存新的可用私有技能版本
- **WHEN** 保存新的可用私有技能版本
- **THEN** 清除当前草稿镜像，旧版本保持不可变。

### Requirement: 技能草稿区统一位于 `workspace/skill-drafts` 并双向同步
系统 MUST 将个人技能草稿统一保存在 `tenants/<tenant_dir>/users/<user_dir>/workspace/skill-drafts/<name>/`，不再按会话子目录拆分，也不挂载独立的 `/drafts` 虚拟根。Native 使用 `/workspace/skill-drafts/<name>/`，Codex 使用相对路径 `skill-drafts/<name>/`，并通过 `NEXUS_SKILL_DRAFTS_DIR` 暴露该目录。新建和直接编辑统一在该目录进行，查看已有版本时复制到草稿。管理与保存前校验并同步改动，忽略临时缓存，执行安全扫描与版本发布；保存或删除草稿后清理 `<name>/` 及已清空的 `skill-drafts/` 目录。

#### Scenario: 跨会话与跨运行时编辑同名技能草稿
- **WHEN** 用户在不同会话（Native 或 Codex）编辑同一智能体下的同名技能草稿
- **THEN** 双方共用同一个 `workspace/skill-drafts/<name>/` 与数据库草稿记录，保存前同步磁盘改动并校验基线。

### Requirement: 技能工作区独立于执行环境与终端工具组
- 私有技能和草稿 MUST 通过轻量的 `SkillWorkspace` 操作用户的技能目录与会话草稿目录，独立于终端工具开关。
- 只有执行命令、文件工具、运行技能脚本（`run_skill`）或构建依赖环境时才依赖智能体选定的执行环境档位（可以是 `local`、`docker`、`bwrap`、`ssh` 或 `managed`）。
- 读取技能正文与资料 MUST 不依赖执行环境，也不向模型泄露宿主机路径。

#### Scenario: 关闭通用终端并读取技能说明
- **WHEN** 关闭通用终端并读取技能说明
- **THEN** 已授权的参考文本仍可用。

### Requirement: 自定义技能草稿支持依赖清单并构建独立环境
- 依赖构建完成前 MUST 保留数据库草稿。版本激活仅清理内容及基线与送审摘要相符的草稿。
- 私有技能草稿（`manage_skill` 与 `/workspace/skill-drafts/<name>/` 双向同步）MUST 允许根目录依赖清单 `requirements.txt`、`package.json` 与 `package-lock.json`，同时继续拒绝其他非白名单根目录文件。
- 发布含 `requirements.txt` / `package.json` 的自定义技能时，MUST 执行清单预检（`requirements.txt` 禁止 `-e`/`-r`/`--index-url`/URL，`package.json` 须为合法 JSON 对象），并通过既有后台构建流水线在 `runtime/skill_envs/<profile>/` 中构建该技能版本独立的虚拟环境。

#### Scenario: 技能包含依赖清单
- **WHEN** 技能包含依赖清单
- **THEN** 先校验清单，环境构建成功后方可运行。

### Requirement: 共享技能缓存与回收
平台 MUST 依据数据库归属和版本选择缓存，禁止按用户复制系统和空间技能。系统技能缓存在 `runtime/skills/`，空间技能缓存在 `tenants/<tenant>/skills/`，私有技能保存在所属用户的 `skills/`。平台执行端按授权创建 `runtime/skill_views/<execution_id>/` 临时视图，脚本持久数据与临时文件分别使用共享 `data/`（支持自定义子目录，不强制锁定在 `skills/<skill_id>/`）和 `tmp/runs/<execution_id>/`。

#### Scenario: 多用户运行与撤权
- **WHEN** 两个用户运行同一系统技能，随后其中一个成员被移除
- **THEN** 复用经校验的缓存，隔离运行视图。撤权并取消对应任务，在执行终止且租约释放后只回收该成员在该空间的目录。

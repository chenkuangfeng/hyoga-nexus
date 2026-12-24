## MODIFIED Requirements

### Requirement: 工作区顶层与业务目录布局
`<workspace_root>`（默认 `data/workspaces`）MUST 按以下三层顶层目录组织：
- `runtime/`：部署级基础设施（`skill_envs/<profile>/`、`skill_views/<execution_id>/`、`staging/<version_id>/`、`locks/`、`policies/<profile>.json`、`profiles.json`、`quota_projects.json`、`acceptance[-<profile>].json`）。
- `artifacts/`：已登记的可下载交付物归档。
- 用户根为 `tenants/<tenant>/users/<user>/`，其下严格分离 `workspace/` 与 `runtime/`：
  - `workspace/` 为纯用户业务工作空间（直接对应前端工作空间右侧栏 `/`），Native 与 Codex 共用，语义子目录包括 `projects/`、`data/`（可直接读写编辑并自由组织自定义子目录）与 `uploads/`，同时支持根目录自定义文件与文件夹；旧版 `workspace/project` 按需自动迁移为 `workspace/projects`。
  - `runtime/` 保存全部用户级内部运行态，包括 `.codex/`、`home/`、`skills/`（私有技能投射缓存）、`tmp/`（含 `runs/<execution_id>/` 与 `skills/<session>/` 草稿镜像）、`publications/` 以及 `sessions/<session>/outputs/`（会话交付暂存目录）；旧版遗留在 `workspace/` 下的运行态子目录按需迁移至 `runtime/`，且不计入用户工作空间文件配额。

#### Scenario: Native 工作空间上下文
- **WHEN** Native 开放工作区工具
- **THEN** 系统上下文 MUST 说明用户右侧栏直接可见的 `/workspace`（含 `/workspace/projects`、`/workspace/data`、`/workspace/uploads` 及自定义文件）与本轮交付目录 `/outputs`，与前端目录约定完全一致，且不注入工作区 `AGENTS.md` 项目规则。

#### Scenario: 旧运行目录仍遗留在工作区
- **WHEN** 用户工作区存在旧版 `workspace/{sessions,home,skills,tmp}` 或 `workspace/project`
- **THEN** 在持有用户租约时安全迁移至 `runtime/` 与 `workspace/projects`（目标已存在时隐藏遗留受管项），不阻塞 Native 或 Codex 启动；目标根被符号链接重定向时拒绝执行。

#### Scenario: 空根首次执行
- **WHEN** 同一用户启动不同智能体
- **THEN** 共用 `runtime/` 下的 CLI 状态与 `home/`，共用 `workspace/` 下的工作文件与 `data/`，草稿镜像与会话输出在 `runtime/` 内按会话隔离，`workspace/` 中不产生任何空运行目录。

### Requirement: 技能保存投射与加载一致性
Worker MUST 将 ready 私有版本只读发布到用户运行根 `runtime/skills/<name>@<hash12>/`，清理当前草稿。保存变更或回滚后失效会话快照和用户预热缓存。Native 加载仅返回正文、版本标识和文本清单，禁止改写技能环境或投射到通用终端。加载、读文件和执行在安装中或构建失败时分别返回 `skill_installing` 或 `skill_build_failed`。

#### Scenario: 保存新的可用私有技能版本
- **WHEN** 保存新的可用私有技能版本
- **THEN** 投射缓存位于 `runtime/skills/`，不出现在用户 `workspace/` 文件树中，清除当前草稿镜像且旧版本保持不可变。

### Requirement: 技能草稿区 `/drafts` 独立挂载与双向同步
沙箱 MUST 将可写 `/drafts` 映射到用户运行根的 `runtime/tmp/skills/<session>/`，与只读 `/skills` 分开。Docker、bwrap 与 Local 通过 `NEXUS_SKILL_DRAFTS_DIR` 暴露目录。新建和直接编辑使用 `/drafts/<name>/`，查看已有版本时复制到草稿。管理与保存前校验并同步改动，忽略临时缓存，执行扫描、审批和版本发布。保留非空草稿。

#### Scenario: 两个会话编辑同名技能草稿
- **WHEN** 两个会话编辑同名技能草稿
- **THEN** 文件工具只读写当前会话在 `runtime/tmp/skills/<session>/` 下的镜像，保存前复核数据库草稿。

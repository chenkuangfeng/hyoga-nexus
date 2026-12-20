## MODIFIED Requirements

### Requirement: 工作区顶层与业务目录布局
`<workspace_root>`（默认 `data/workspaces`）MUST 按以下三层顶层目录组织：
- `runtime/`：部署级基础设施（`skill_envs/<profile>/`、`staging/<version_id>/`、`locks/`、`policies/<profile>.json`、`profiles.json`、`quota_projects.json`、`acceptance[-<profile>].json`）。
- `artifacts/`：已登记的可下载交付物归档。
- `tenants/<tenant_dir>/`：空间目录。业务工作区继续按 `agents/<agent_dir>/users/<user_dir>/` 逐级隔离，包含按需创建的 `home/`、`data/`（含 `tmp/`）、`skills/`（含 `drafts/`）与 `sessions/<session_dir>/{workspace,outputs}`；用户级 Codex 状态位于同级的 `users/<user_dir>/codex/`，不得放入智能体目录。

#### Scenario: 新部署生成单一业务树
- **WHEN** 首次运行 Native 或 Codex 智能体
- **THEN** 业务文件只出现在 `tenants/<tenant_dir>/agents/<agent_dir>/users/<user_dir>/` 下，Codex 线程只出现在 `tenants/<tenant_dir>/users/<user_dir>/codex/` 下，不再创建顶层 `.codex_homes`

#### Scenario: 目录名与数据库一致
- **WHEN** 空间、成员、智能体或会话显示名变化
- **THEN** 既有目录名保持不变，路径始终使用数据库中持久化的 `workspace_dir_name`

## ADDED Requirements

### Requirement: 用户级 Codex 状态目录
平台 MUST 在 `tenants/<tenant_dir>/users/<user_dir>/codex/` 保存用户级 Codex 状态（`config.toml`、`auth.json`、线程 rollout 与 HOME），按 `(tenant_id, principal_id)` 隔离，跨该用户的全部 Codex 智能体共享。目录名 MUST 使用持久化的显示名，不得使用 UUID；`codex` MUST 作为布局保留名，不得被空间、成员、智能体或会话的目录名占用。Codex 目录 MUST 不加入会话沙箱可写根。

#### Scenario: 同一用户跨智能体共享线程
- **WHEN** 同一用户在不同 Codex 智能体中运行
- **THEN** 两者使用同一个 `tenants/<tenant_dir>/users/<user_dir>/codex/`，各自写入独立线程，互不阻塞

#### Scenario: 迁移旧目录
- **WHEN** 部署从 `.codex_homes/<tenant_uuid>/users/<principal_uuid>/` 升级
- **THEN** 迁移命令按数据库解析显示名并把目录移动到新路径；未迁移时 Worker 回退旧路径并记录告警，删除逻辑同时覆盖两处

#### Scenario: 成员移出空间
- **WHEN** 成员被移出空间
- **THEN** 删除该成员的新、旧 Codex 目录；其他用户与其他空间的目录不受影响

### Requirement: 统一技能物料化
Native 沙箱与 Codex 原生终端 MUST 使用同一份按内容哈希命名的只读技能投影 `agents/<agent_dir>/users/<user_dir>/skills/<name>@<hash12>/` 和同一套投影校验。Codex 原生终端 MUST 从该投影构建按 Run 过滤的视图，保持脚本可见性规则；不得从数据库重复发布整套技能，也不得把视图写入 `CODEX_HOME`。`toolbox` 只负责检索、加载与审批，不作为技能文件的第二份存储。

#### Scenario: 两种运行时看到相同投影
- **WHEN** 同一智能体先由 Native 运行并投射某技能，随后由 Codex 原生终端运行
- **THEN** Codex 视图引用同一 `<name>@<hash12>/` 内容，不重复落盘，不改变文件内容

#### Scenario: 脚本可见性保持
- **WHEN** 技能带依赖清单或没有可用解释器
- **THEN** Codex 原生终端的过滤视图不暴露该技能的 `scripts/`，与现有原生终端规则一致

#### Scenario: 跨智能体不可见
- **WHEN** 同一用户在不同智能体下运行
- **THEN** 各自 `/skills` 与 `/drafts` 只包含该智能体目录下的投影与草稿

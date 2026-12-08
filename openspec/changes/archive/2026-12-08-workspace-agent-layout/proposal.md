# 变更提案：按空间与智能体组织工作区及私有技能隔离

## 动机

当前 `<workspace_root>`（默认 `data/workspaces`）以裸 UUID 命名并按 `<tenant_id>/<session_id>` 与 `<tenant_id>/users/<user_id>` 扁平展开，存在四个问题：
1. 根目录散落多个下划线控制目录（`_skill_envs`、`_staging`、`_execution_locks`、`_profile_policies`、`_sandbox_profiles.json`、`_quota_projects.json`、`_artifacts`），维护不便。
2. 业务路径全是 UUID，运维和开发定位空间、智能体、用户和会话成本高。
3. 私有技能目前只按 `(tenant_id, owner_user_id)` 隔离，在某一个智能体对话中沉淀的私有技能会泄漏到同一用户在该空间的其他智能体中。
4. 沙箱会话初始化时即提前创建 `workspace/`、`outputs/` 等目录，纯文本对话也会在 `sessions/` 下留下大量空文件夹。

参考 Hermes Agent 的 `profiles/<agent>/` 分层哲学，结合多租户、多用户平台的安全边界，将工作区重构为 `runtime/`、`artifacts/`、`tenants/` 三大顶层目录，按“空间 → 智能体 → 用户 → 会话”分层，采用稳定纯名称目录并持久化到数据库，私有技能归属细化到具体智能体，并全面改为懒创建与空目录自动清理。

## 范围

- 顶层目录收敛为 `runtime/`、`artifacts/`、`tenants/`。
- 为 `tenants`、`agents`、`users`、`sessions` 增加持久化的纯名称目录字段 `workspace_dir_name`（规范化名称，重名自动追加 `-2`/`-3`，改名不移动已有目录）。
- 业务工作区调整为 `tenants/<tenant>/agents/<agent>/users/<user>/{home,data,skills,sessions/<session>/{workspace,outputs}}`。
- 私有技能（`skills`）与草稿（`skill_drafts`）增加 `agent_id` 作用域，对话创建/修改/保存/索引/搜索均严格限定在所属智能体；不保留无 `agent_id` 的历史私有技能兼容。
- 沙箱工作区改为懒创建，Run 结束自动回收空的 `sessions/<session>/` 及空父级 `sessions/`，确保无内容会话不产生空目录。
- 同步 Worker、会话删除清理、HTTP API 与 Web 「我的技能」面板。

## 非目标

- 不将数据库中的指令、凭据、记忆或技能定义迁移为文件系统权威来源。
- 不支持对象改名时在线重命名已被容器/Worker 挂载的磁盘目录。
- 不迁移旧的 `<workspace_root>/<tenant_id>/<session_id>` 历史磁盘数据与旧的无 `agent_id` 私有技能（由用户重新分配）。

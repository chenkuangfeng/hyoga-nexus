# 设计文档：空间 → 智能体工作区布局与智能体级私有技能

## 1. 目录布局映射

| 原路径 | 新路径 | 说明 |
| --- | --- | --- |
| `<root>/_skill_envs/<profile>/` | `<root>/runtime/skill_envs/<profile>/` | 依赖环境 |
| `<root>/_staging/<version_id>/` | `<root>/runtime/staging/<version_id>/` | 构建暂存区 |
| `<root>/_execution_locks/` | `<root>/runtime/locks/` | 跨 Worker 锁 |
| `<root>/_profile_policies/<profile>.json` | `<root>/runtime/policies/<profile>.json` | 档位策略 |
| `<root>/_sandbox_profiles.json` | `<root>/runtime/profiles.json` | 档位注册表 |
| `<root>/_quota_projects.json` | `<root>/runtime/quota_projects.json` | 配额项目表 |
| `<root>/acceptance[-<profile>].json` | `<root>/runtime/acceptance[-<profile>].json` | 验收报告 |
| `<root>/_artifacts/` | `<root>/artifacts/` | 产物归档 |
| `<root>/<tenant_id>/<session_id>/{workspace,outputs}` | `<root>/tenants/<tenant>/agents/<agent>/users/<user>/sessions/<session>/{workspace,outputs}` | 每会话独立工作区与交付物 |
| `<root>/<tenant_id>/users/<user_id>/{skills,data}` | `<root>/tenants/<tenant>/agents/<agent>/users/<user>/{skills,data,home}` | 智能体×用户持久区与子进程 HOME |

锁标识（`leases.session_name`）与 Docker 容器名（`container_name`）继续以稳定 UUID 哈希生成，避免 Unicode/长名称引发跨平台或 Docker 命名限制。

## 2. 稳定纯名称生成器（`nexus_platform.workspace_names`）

- 规范化规则：
  1. NFKC 归一化并去除首尾空白和点号；
  2. 将 `/`, `\`, `:`, `*`, `?`, `"`, `<`, `>`, `|`, 控制字符及连续空白替换为 `-`，合并连续 `-`；
  3. 长度限制 64 字符；为空或命中保留名（`.`、`..`、Windows 设备名 `CON`/`PRN`/`AUX`/`NUL`/`COM1-9`/`LPT1-9`、布局保留字 `runtime`/`artifacts`/`tenants`/`agents`/`users`/`sessions`/`skills`/`data`/`home`/`workspace`/`outputs`）时使用回退前缀（`tenant`/`agent`/`user`/`session`）或追加 `-dir`；
  4. 同作用域内按数据库查重：若已被占用，依次尝试 `<base>-2`, `<base>-3`, ... 并依赖数据库唯一约束防并发冲突。
- 数据模型变更：
  - `tenants.workspace_dir_name`（`String(120)`，唯一索引 `uq_tenants_workspace_dir_name`）
  - `agents.workspace_dir_name`（`String(120)`，唯一索引 `uq_agents_tenant_workspace_dir` on `(tenant_id, workspace_dir_name)`）
  - `users.workspace_dir_name`（`String(120)`，唯一索引 `uq_users_workspace_dir_name`）
  - `sessions.workspace_dir_name`（`String(120)`，唯一索引 `uq_sessions_owner_workspace_dir` on `(tenant_id, owner_user_id, workspace_dir_name)`）
- `ensure_workspace_dir_name(db, record)` 保证老数据与测试直接建行时在首次解析路径前自动分配并持久化，无需修改每个构造点。

## 3. 懒创建与空目录回收

- `HostFileStore`：移除 `__init__` 中的 `mkdir`；读/列表操作对不存在的目录安全返回空或 `sandbox_not_found`；写操作时按需 `parent.mkdir(parents=True, exist_ok=True)`。
- `SandboxManager.session(...)`：接受可选 `agent_id`、`tenant_dir`、`agent_dir`、`user_dir`、`session_dir`（同时保留仅传 `tenant_id`/`session_id` 时的安全默认回退以便低层沙箱单测稳定运行）；移除初始化阶段的提前 `mkdir`。
- 各后端（`LocalExecutor`、`DockerBackend`、`BwrapExecutor`）：在 `run` / `run_argv` / `ensure` 真正执行命令时按需创建所需挂载目录（含 `home/`、`data/`、`data/tmp/`、`workspace/`、`outputs/`），并将子进程 `HOME` 指向用户在该智能体下的 `home/` 目录（Docker/bwrap 挂载为 `/home/sandbox` 或 `/workspace` 隔离，local 指向 `home/`）。
- `SandboxSession.cleanup_empty()`：在 `execute_native` 结束并登记完 artifacts 后调用，若 `outputs/`、`workspace/`、`<session_dir>/`、`sessions/` 为空则逐层 `rmdir`（忽略非空或不存在）。

## 4. 按智能体隔离私有技能

- Alembic 迁移（基于 `82f61bd1c870`）：
  1. 添加 4 个 `workspace_dir_name` 列及唯一索引；
  2. 清理历史 `skill_drafts` 和 `skills WHERE owner_user_id IS NOT NULL`（用户确认不兼容历史）；
  3. `skills` 新增 `agent_id` 列（FK `agents.id` `ON DELETE CASCADE`，nullable=True：库技能与内置技能为 NULL，私有技能非空），重建 `uq_skills_private_name` 为 `(tenant_id, agent_id, owner_user_id, name)`；
  4. 重建 `skill_drafts` 表，主键改为 `(tenant_id, agent_id, owner_user_id, name)`（带 `agent_id` 外键 `ON DELETE CASCADE`）。
- 平台服务层：
  - `private.py` 所有读写函数增加 `agent_id: UUID` 参数；`listing` 支持可选 `agent_id` 过滤并在每条返回中附带 `agent_id` 与 `agent_name`。
  - `service.py` 中 `usable_version`、`search_usable`、`build_skill_index` 通过 `agent_version_id` 查得 `agent_id`，仅加载该 `agent_id` 下的本人私有技能。
  - `store.py` 从 `run.config_snapshot['agent_id']` 获取 `agent_id` 传给 `private.*`。
  - `submissions.py` 与 HTTP API `/my-skills*`、`/my-skill-drafts/{name}`、`/skill-submissions` 支持 `agent_id` 参数。
  - 前端 `NexusMySkillsPanel.vue` 展示技能/草稿所属智能体，并在所有操作请求中透传 `agent_id`。

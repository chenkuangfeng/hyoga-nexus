# 变更提案：工作区会话目录采用“会话标题 + ID”命名

## 动机

在 `2026-12-08-workspace-agent-layout` 中，工作区业务目录统一改为数据库持久化的纯名称映射。空间（`tenants`）、智能体（`agents`）、用户（`users`）数量有限且显示名称稳定，适合纯名称；但会话（`sessions`）数量多、常出现相同或空白初始标题，仅用纯会话名容易产生大量 `session`、`session-2`、`session-3` 序号目录，也不便于通过日志或数据库中的 `session_id` 在磁盘上直接定位对应会话目录。

因此将 `sessions/` 一层的目录命名调整为“规范化会话标题 + 会话 ID”（`<title>-<session_id>`），在保留人工可读性的同时确保与 `session_id` 精确一一对应；空间、智能体、用户三层目录命名规则保持不变。

## 范围

- 调整 `nexus_platform.workspace_names.ensure_session_dir` 与 `resolve_workspace_dirs`，使新分配的 `sessions.workspace_dir_name` 采用 `<sanitized_title>-<session_id>` 格式（标题为空、非法或命中保留名时回退为 `session-<session_id>`）。
- 保持 `tenants`、`agents`、`users` 三层目录的纯名称映射规则不变。
- 保持已持久化的 `sessions.workspace_dir_name` 稳定性（改名或后续执行不迁移已有目录）。
- 同步更新单元测试、架构与沙箱设计文档及 OpenSpec 活规格。

## 非目标

- 不修改数据库表结构或 `sessions.workspace_dir_name` 列定义（现有 `String(120)` 足以容纳最长 64 字符规范化标题 + `-` + 36 字符 UUID = 101 字符）。
- 不重命名或迁移磁盘上已存在的历史会话目录。
- 不改变 `tenants`、`agents`、`users` 的目录命名策略。

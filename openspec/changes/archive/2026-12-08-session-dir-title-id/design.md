# 设计文档：会话目录采用“会话标题 + ID”命名

## 1. 命名规则

在 `nexus_platform.workspace_names` 中：

- `tenants`、`agents`、`users` 保持纯名称映射（`sanitize_dir_name(name, fallback)` + 作用域内 `-2`/`-3` 去重）。
- `sessions` 调整为 `<title>-<session_id>`：
  1. `title = sanitize_dir_name(session.title, 'session')`：沿用既有 NFKC 归一化、非法字符替换、保留名回退与最长 64 字符截断规则；标题为空、全非法字符或命中保留名时回退为 `session`。
  2. 拼接完整 UUID：`base = f'{title}-{session.id}'`（例如 `周报整理-550e8400-e29b-41d4-a716-446655440000` 或 `session-550e8400-e29b-41d4-a716-446655440000`）。
  3. 长度边界：`len(title) <= 64`，`len(str(session.id)) == 36`，拼接后总长不超过 101 字符，满足数据库 `String(120)` 及 `SandboxManager._valid_segment`、`deletion._valid_dir_segment` 的 `<= 120` 约束，无需 Alembic 迁移。
  4. `resolve_workspace_dirs` 在会话记录缺失时回退为 `f'session-{session_id}'`。
  5. 继续通过 `_allocate` 持久化至 `sessions.workspace_dir_name`；既有记录若已有 `workspace_dir_name` 则原样返回，改名不移动已有目录。

## 2. 兼容性与边界

- 同一用户下两个同名会话天然拥有不同目录名（`<title>-<id1>` 与 `<title>-<id2>`），避免 `-2`/`-3` 歧义。
- `SandboxManager.session`、会话删除（`sessions/deletion.py`）与 Worker 执行均透明消费 `workspace_dir_name`，无需额外协议变更。

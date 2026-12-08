# 规格增量：workspace-agent-layout

### MODIFIED Requirements

#### Requirement: 持久化目录映射
- `tenants`、`agents`、`users` MUST 各自持久化稳定的纯名称 `workspace_dir_name`（不含 UUID 后缀），同一作用域下重名时自动追加 `-2`、`-3` 序号并受数据库唯一约束保护。
- `sessions` MUST 持久化稳定的 `workspace_dir_name`，格式为 `<sanitized_title>-<session_id>`（规范化后的会话标题拼接完整会话 UUID；标题为空、非法或命中保留名时标题部分回退为 `session`），总长度不超过 120 字符并受数据库唯一约束保护。
- 名称规范化规则 MUST 清理非法路径字符、路径穿越段与跨平台保留名。
- 对象创建并分配目录名后保持稳定，后续修改显示名称或会话标题不重命名既有目录，确保运行中的挂载与持久数据不中断。

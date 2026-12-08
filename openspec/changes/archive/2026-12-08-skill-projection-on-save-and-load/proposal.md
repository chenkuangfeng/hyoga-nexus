# 变更提案：修复技能保存与加载时的沙箱投射、索引刷新与状态反馈

## 动机

用户通过 `manage_skill` + `save_skill` 保存含 `scripts/` 的私有技能并在后续对话中调用 `load_skill` 时，出现三个影响可用性的问题：
1. `save_skill` 删除了 `skills/drafts/<name>/` 镜像，但未立即将已就绪版本投射到 `skills/<name>@<hash>/`，磁盘上看不到已保存技能；同时未失效当前会话的 `SessionSkillSnapshotRecord` 与预热缓存 `ConversationPreparationRecord`。
2. `load_skill` 仅在正文包含字面 `${NEXUS_SKILL_DIR}` 时才调用 `sandbox.project_skill()`，且未返回附属文件列表（如 `scripts/...`）与只读投射目录路径，导致带脚本技能在沙箱中表现为“脚本目录未挂载”。
3. `load_skill`、`read_skill_file`、`run_skill` 未将平台异常转换为可操作错误码，且私有技能在依赖安装中（`installing`）或构建失败（`failed`）时一律报 `skill_unavailable`，最终被工具网关吞为 `tool_failed`。

## 范围

- `save_skill` / `rollback_skill` 成功后清理当前会话技能快照与当前用户的会话预热缓存；`save_skill` 生成 `ready` 版本时立即将其只读投射到 `skills/<name>@<hash前12位>/`。
- `load_skill` 加载包含附属文件（或含 `${NEXUS_SKILL_DIR}`）的技能时自动只读投射到沙箱 `skills/` 目录，并在返回末尾附带附属文件清单、只读目录路径与脚本执行提示。
- `read_for_run` / `prepare_exec` 对调用者本人在当前智能体下处于 `installing` 或 `failed` 状态的私有技能返回明确的 `Conflict` 错误码（不泄露他人或未绑定技能）；`load_skill`、`read_skill_file`、`run_skill` 统一经 `_failure()` 返回稳定错误码。
- 补充单元与集成回归测试并同步更新文档与规格。

## 非目标

- 不改变数据库作为技能事实源的架构，不将 `skills/` 目录改为可写权威存储。
- 不改变既有权限边界与技能扫描/放行策略。

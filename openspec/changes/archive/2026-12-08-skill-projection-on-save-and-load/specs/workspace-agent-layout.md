# 规格增量：workspace-agent-layout

### ADDED Requirements

#### Requirement: 技能保存与加载的沙箱投射及缓存一致性
- `save_skill` 保存为 `ready` 状态的私有技能版本后，Worker MUST 在清理 `skills/drafts/<name>/` 草稿镜像的同时将该版本只读投射到 `tenants/<tenant>/agents/<agent>/users/<user>/skills/<name>@<hash前12位>/`。
- `save_skill`（非未变更）与 `rollback_skill` 成功后，MUST 失效当前会话的技能快照与当前用户的会话预热缓存，使后续 Run 立即感知最新技能版本。
- `load_skill` 加载带附属文件（或引用 `${NEXUS_SKILL_DIR}`）的技能时，若沙箱可用 MUST 自动只读投射该技能版本到 `skills/` 目录，并在返回结果中列出附属文件与只读目录路径。
- 当调用者本人在当前智能体下的私有技能处于 `installing` 或 `failed` 状态时，`load_skill` / `read_skill_file` / `run_skill` MUST 返回明确状态错误码（`skill_installing` / `skill_build_failed`）而非吞为通用 `tool_failed`。

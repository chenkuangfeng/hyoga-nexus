# 设计文档：技能保存与加载投射、索引刷新与错误透出

## 1. `save_skill` 与 `rollback_skill` 后的投射与缓存失效

- `DurableRuntimeStore._invalidate_skill_caches(db, run)`：
  - 删除 `SessionSkillSnapshotRecord.session_id == run.session_id`；
  - 删除 `ConversationPreparationRecord.tenant_id == run.tenant_id` 且 `user_id == run.principal_id`。
  - 在 `skill_save`（非 `unchanged`）与 `skill_rollback` 事务内调用。
- `DurableRuntimeStore.skill_save`：
  - 当 `out.get('build_state') == 'ready'` 且 `out.get('version_id')` 存在时，组装该版本的全部文件（`SKILL.md` + `SkillVersionFileRecord` + `_binary_files`），通过内部键 `out['_workspace_projection'] = (out['content_hash'], files)` 传给 `RunServices.skill_save`。
- `RunServices.skill_save`：
  - `projection = result.pop('_workspace_projection', None)` 确保内部键不外泄；
  - 先删除 `skills/drafts/<name>/` 草稿镜像；
  - 若 `projection` 存在且 `self.sandbox` 支持 `project_skill`，best-effort 调用 `sandbox.project_skill(name, content_hash, files)` 将正式版本即时落盘到 `skills/<name>@<hash前12位>/`。

## 2. `load_skill` 自动投射与文件清单

- `DurableRuntimeStore._with_skill_dir(name, text, sandbox, *, include_manifest: bool = False)`：
  - 读取当前授权版本的 `(content_hash, files)`；
  - 提取除 `SKILL.md` 外的排序附属文件列表 `attachments`；
  - 当 `sandbox is not None` 且（`'${NEXUS_SKILL_DIR}' in text` 或 `attachments` 非空）时，调用 `sandbox.project_skill(name, content_hash, files)` 获得 `skill_dir`，若含 `${NEXUS_SKILL_DIR}` 则替换；
  - 当 `include_manifest=True` 且存在 `attachments` 或 `skill_dir` 时，在文本末尾附加：
    - `Skill files: ...`（最多 30 条，超出标明剩余数量）；
    - `Skill directory (read-only): <skill_dir>`（仅当成功投射）；
    - 若存在 `scripts/` 文件，追加 `Run scripts with run_skill(name="<name>", script="<path>") or inspect files with read_skill_file.`。
- 无沙箱时跳过投射并保持 `${NEXUS_SKILL_DIR}` 原样，仍可展示 `Skill files:` 提示 `read_skill_file`。

## 3. 私有技能构建状态反馈与工具错误处理

- `nexus_platform.skills.service._raise_unavailable(db, tenant_id, agent_version_id, name, user_id)`：
  - 仅在 `user_id` 非空时检查调用者本人在同一 `agent_id` 下同名未归档私有技能的最新版本；
  - 若 `latest.build_state == 'installing'`，抛 `Conflict('skill_installing')`；
  - 若 `latest.build_state == 'failed'`，抛 `Conflict(f'skill_build_failed:{latest.build_error or "unknown"}')`；
  - 其他一切情况维持 `NotFound('skill_unavailable')`。
- `packages/tools/src/nexus_tools/builtins/skills.py`：
  - `load_skill`、`read_skill_file` 与 `run_skill` 均捕获平台/未预期异常并经 `_failure(...)` 返回可操作的 `ToolResult(error_code=...)`。

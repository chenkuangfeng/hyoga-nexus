# 实施任务：内置工具重命名 (2026-12-06-tool-renaming)

- [ ] 1. 更新 `nexus_core/native/policy.py`：`BUILTIN_TOOL_NAMES` 换新名、`RETIRED_TOOL_NAMES` 加 20 个旧名、`SANDBOX_TOOL_NAMES`/`KNOWLEDGE_TOOL_NAMES` 同步
- [ ] 2. 改工具定义名：`sandbox.py`、`skills.py`、`memory.py`、`knowledge.py`、`media.py`、`schedule.py`、`checkpoint.py`（ToolDefinition 名 + 内部函数/注释）
- [ ] 3. 同步按名判断逻辑：`dispatcher.py`、`recovery.py`、`tool_history.py`、`tool_summaries.py`、`preparation.py`、`skills/service.py`、`tool_gates.py`、gateway 的 `read_tool_output` 引用
- [ ] 4. 同步 `nexus_platform/skills/*` 里 `exec_skill`/`load_skill`/`read_skill_file` 的引用
- [ ] 5. 前端：`agent-tool-icons.ts`、`toolbox.ts`/`toolboxSkills.ts`、`skillToolDisplay.ts`、`skillUpgrade.ts`、i18n 文案、`config/toolbox.ts`
- [ ] 6. 更新测试：`tests/test_tool_groups.py`、`test_tool_search.py`、`test_skill_*.py`、`test_exec_skill.py`、`test_parallel_tool_models.py` 等引用旧名处
- [ ] 7. 文档：`packages/tools/docs/design.md`、`docs/architecture.md` 2.6/2.9、`apps/web/docs/design.md` 相关段落
- [ ] 8. 运行后端专项测试 + 前端 `pnpm type-check`
- [ ] 9. 归档（tasks 全绿后）

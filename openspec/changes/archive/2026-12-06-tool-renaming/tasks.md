# 实施任务：内置工具重命名 (2026-12-06-tool-renaming)

- [x] 1. 更新 `nexus_core/native/policy.py`：`BUILTIN_TOOL_NAMES` 换新名、`RETIRED_TOOL_NAMES` 加 20 个旧名、`SANDBOX_TOOL_NAMES`/`KNOWLEDGE_TOOL_NAMES` 同步
- [x] 2. 改工具定义名：`sandbox.py`、`skills.py`、`memory.py`、`knowledge.py`、`media.py`、`schedule.py`、`checkpoint.py`（ToolDefinition 名 + 内部函数/注释）
- [x] 3. 同步按名判断逻辑：`dispatcher.py`、`recovery.py`、`tool_summaries.py`、`preparation.py`、`skills/service.py`、guard 规则 JSON
- [x] 4. 同步 `nexus_platform/skills/*`、`mcp/*`、`nexus_memory/switches.py`、`nexus_worker/*` 里的引用
- [x] 5. 前端：`legacy-tool-names.ts`、`agent-tool-icons.ts`、`tool-icons.ts`、`tool-capabilities.ts`、`nexusAgentForm.ts`、i18n 文案、e2e/单测
- [x] 6. 更新测试：`tests/test_*.py`、前端 node 测试（引用旧名处）
- [x] 7. 文档：`packages/tools/docs/design.md`、`docs/architecture.md` 2.6/2.9、`apps/web/docs/design.md`、roadmap 相关段落
- [x] 8. 运行后端专项测试（400+ 通过）；前端 `pnpm type-check` 因本机 1.8GB 内存 OOM 未跑，`legacy-tool-names` node 测试通过
- [ ] 9. 归档（tasks 全绿后）

# 实施与验收清单

- [x] 智能体编辑器表单增加 `working_memory` 字段，新建时读取个人默认值，保存时只写关闭值。（实现：`apps/web/core/src/components/agent-editor/nexusAgentForm.ts`）
- [x] 模型配置中增加“每回合工作记忆”开关和中英文说明。（实现：`NexusAgentEditorModal.vue`、`runtimeSettingsMessages.ts`）
- [x] 后端校验该行为键必须是布尔值。（实现：`packages/platform/src/nexus_platform/agents/generation.py`；验证：`tests/test_publish_native_validation.py` 通过）
- [x] 补充前端表单用例并通过相关测试。（验证：`runtimeInheritance.test.ts` 3 项、`NexusAgentEditorModal.test.ts` 16 项通过；`pnpm type-check` 仍报既有 `KnowledgeBase.vue` 的 `wiki_view` 错误，未涉及本次改动）
- [x] 同步 Web 模块设计与 OpenSpec 规格。

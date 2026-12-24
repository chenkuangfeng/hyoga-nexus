# 实施与验收清单

## 1. 后端：批量删除会话与上传原子去重

- [ ] 1.1 在 `apps/api/src/nexus_api/schemas/platform.py` 与 `apps/api/src/nexus_api/http/platform.py` 新增 `POST /api/v1/tenants/{tenant_id}/sessions/batch-delete`（1–50 条去重、`force`、逐条鉴权与 `deleted`/`pending`/`failed` 汇总响应）。
- [ ] 1.2 在 `packages/sandbox/src/nexus_sandbox/workspace_browser.py` 与 `apps/api/src/nexus_api/http/workspace_files.py` 为上传接口增加 `auto_rename: bool = False`，在用户变更租约内实现原子递增重命名并记录最终路径审计。
- [ ] 1.3 补充后端测试（`tests/test_session_deletion.py` 与 `tests/test_workspace_files_api.py`）：覆盖批量删除混合状态（已完成/运行中/非本人/跨租户/超限校验）及 `auto_rename=true/false` 重名并发边界。

## 2. 前端：侧栏批量删除对话

- [ ] 2.1 在 `apps/web/core/src/api/native-runs.ts` 新增 `batchDeleteSessions()` 类型化封装；补充 6 语言 i18n 文案。
- [ ] 2.2 在 `apps/web/workspace/src/components/menu.vue` 接入批量管理入口、全选/反选、底部批量删除条、仅本人非删除中会话可选、`50` 条分批调用、批量未另存产物汇总确认弹窗、删除中轮询与当前会话跳转。
- [ ] 2.3 补充前端单元/组件测试，覆盖批量选择过滤、未另存产物汇总保护与部分 pending/failed 结果处理。

## 3. 前端：对话框快捷上传文件并自动引用

- [ ] 3.1 在 `apps/web/core/src/api/workspace-files.ts` 为 `uploadWorkspaceFile()` 增加 `autoRename?: boolean` 透传；在 `apps/web/workspace/src/stores/workspacePanel.ts` 增加 `uploading` 占位状态与上限统计。
- [ ] 3.2 在 `apps/web/workspace/src/components/Input-field.vue`（`nexusMode`）恢复附件上传回形针按钮与剪贴板文件粘贴事件，并在上传中禁用发送。
- [ ] 3.3 在 `apps/web/workspace/src/views/chat/NexusChatPage.vue` 与 `WorkspaceAttachments.vue` 接入本地文件选择/拖放/粘贴上传至 `/uploads/`（`autoRename: true`）、文件名清洗、加载中芯片、自动附加引用与右侧栏刷新联动。
- [ ] 3.4 补充前端测试（含更新 `nexusChatPlaceholders.test.ts` 或新增对话框上传与拖放用例），验证上传态、去重引用、失败回退与既有工作区拖放不冲突。

## 4. 文档同步与验证

- [ ] 4.1 同步更新 `apps/web/docs/design/chat.md`、`apps/web/docs/requirements/workspace.md` 与 `apps/api/docs/design.md`。
- [ ] 4.2 执行后端专项 `pytest`、前端 `pnpm type-check` / `pnpm test` / 相关 Playwright 回归与 `scripts/check_docs.py`。

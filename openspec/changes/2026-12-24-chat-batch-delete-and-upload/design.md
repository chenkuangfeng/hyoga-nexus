# 批量删除对话与对话框快捷上传设计

## 1. 左侧会话列表批量删除

### 1.1 后端 API 契约

新增 `POST /api/v1/tenants/{tenant_id}/sessions/batch-delete`（位于 `apps/api/src/nexus_api/http/platform.py`）：

- **请求体（`BatchDeleteSessionsInput`）**：
  - `session_ids: list[UUID]`：必填，`1 <= len <= 50`，服务端按出现顺序去重。
  - `force: bool = True`：默认强制删除（与前端单条删除一致，可停止运行中 Run 并异步清理产物）。
- **响应体（HTTP `200`，`BatchDeleteSessionsView`）**：
  ```json
  {
    "deleted": ["<uuid>"],
    "pending": ["<uuid>"],
    "failed": [
      { "session_id": "<uuid>", "code": "session_unavailable", "message": "..." }
    ]
  }
  ```
- **执行与隔离规则**：
  - 入口先校验当前用户在 `tenant_id` 的有效成员身份；对每个 `session_id` 独立调用既有 `delete_session(db, principal, tenant_id, session_id, force=body.force)`。
  - 严格保留原有所有权校验（非本人会话或跨租户会话均按 `NotFound` / `session_unavailable` 记入 `failed`，避免跨空间/跨用户对象枚举）。
  - 单条返回 `True` 记入 `deleted`；返回 `False`（含活跃任务终止或文件清理中）记入 `pending`；抛出 `PlatformError` 仅记入 `failed` 并继续处理其余条目，不因部分失败回滚已提交条目。
  - 审计与后台清理完全复用既有 `request_deletion()` / `deletion.py` 流水线，重启后可继续完成 `pending` 会话清理。

### 1.2 前端交互与状态管理

涉及 `apps/web/workspace/src/components/menu.vue`、`SessionSidebarRow.vue` 与 `apps/web/core/src/api/native-runs.ts`：

- **进入/退出批量模式**：
  - 侧栏历史会话筛选行右侧增加「批量管理」图标/文字按钮（仅展开态且存在本人可删会话时显示）。
  - 进入后 `SessionSidebarRow` 传入 `:batch-mode="true"`；仅 `owner_user_id === authStore.user?.id` 且不处于 `deleting` 状态的会话可选中，其余项复选框禁用或隐藏。
  - 切换租户、折叠侧栏或退出批量模式时自动清空 `selectedIds`。
- **底部批量操作栏**：
  - 复用 `menu.vue` 已有 `.batch-inline-footer` 样式区域，展示：全选/取消全选（作用于当前可见筛选桶内的可删会话）、已选计数、`取消`、`删除 (N)`。
  - 单次勾选超过 50 条时前端按 50 条分批请求并汇总结果，或限制单次最多选 50 条并明确提示（采用自动按 50 条串行分批，用户无须手动数条数）。
- **未另存产物保护**：
  - 点击「删除 (N)」后，拉取一次 `workspaceOverview('saved')`（分页汇总已另存 `artifact_id` 集合），并对所选会话以受控并发（最多 4 路）调用 `listSessionArtifacts(id)`。
  - 若存在任意会话包含未另存产物，或任一会话产物检查失败，复用删除保护弹窗展示汇总风险（涉及会话数、未另存产物数、最多 4 个代表文件名）与「取消 / 仍然删除」按钮；无未另存产物时展示简洁二次确认弹窗后执行。
- **提交与收尾**：
  - 调用 `batchDeleteSessions(tenantId, ids, true)`：
    - `deleted`：立即发出 `notifySessionMutation({ sessionId, removed: true })`；若包含当前路由打开的会话，跳转 `/platform/creatChat` 并重置 `workspacePanel.resetChat()`。
    - `pending`：全部加入 `deletingSessions`，沿用现有 5s `refreshPendingDeletions()` 轮询直至服务端清理完成。
    - `failed`：按汇总 Toast 反馈“已删除 X 条、后台清理中 Y 条、失败 Z 条”。

---

## 2. 对话框本地文件上传并自动引用

### 2.1 后端原子去重扩展

复用 `POST /api/v1/tenants/{tenant_id}/workspace/files/upload`（`apps/api/src/nexus_api/http/workspace_files.py`）与 `WorkspaceBrowser.create()`（`packages/sandbox/src/nexus_sandbox/workspace_browser.py`）：

- 新增可选查询参数 `auto_rename: bool = False`（默认 `False`，严格保持右侧栏显式路径上传遇到重名返回 `409 workspace_file_exists` 的既有契约）。
- 当 `auto_rename=True` 时，在 `WorkspaceBrowser` 持有用户级变更租约 `user-<user_dir>` 的临界区内解析目标路径：
  - 若目标不存在，直接写入原路径；
  - 若目标已存在，按 `<stem> (1)<suffix>`、`<stem> (2)<suffix>` ...（上限尝试 200 次，仍冲突则附短随机后缀）生成首个未占用路径并原子写入，返回的 `WorkspaceEntry` 携带最终 `path`、`name`、`revision` 与 `size`。
- 路径校验、单文件上限 `MAX_FILE_BYTES`、用户配额检查、禁止受管目录名与审计日志（记录最终落盘路径）全部复用既有逻辑。

### 2.2 前端上传与自动引用流程

涉及 `apps/web/workspace/src/components/Input-field.vue`、`NexusChatPage.vue`、`WorkspaceAttachments.vue`、`apps/web/workspace/src/stores/workspacePanel.ts` 与 `apps/web/core/src/api/workspace-files.ts`：

- **三大触发入口**（仅非 `compact` 嵌入模式且非只读自动化会话时开放）：
  1. **输入栏回形针按钮**：位于 `nexusMode` 左侧控制区（智能体按钮旁），点击触发隐藏 `<input type="file" multiple>`。
  2. **拖放本机文件到输入框**：扩展 `NexusChatPage.vue` 的 `dragOver` / `dropReference`——若 `workspace.dragged` 存在仍走既有工作区引用；否则若 `dataTransfer.files.length > 0`，走本机文件上传流程（并显示轻度拖放高亮态）。
  3. **粘贴剪贴板文件**：在输入框 `onPaste` 中检测到 `clipboardData.files`（如截图或复制的文件）时触发上传；纯文本粘贴不受影响。
- **文件名清洗与数量限制**：
  - 客户端清理文件名中的路径分隔符、控制字符及首尾非法字符（空名回退 `upload-<timestamp>`），组装目标路径 `/uploads/<safeName>`，调用 `uploadWorkspaceFile(path, file, { autoRename: true })`。
  - 引用总数（已挂 `pending` + 上传中 `uploading`）受限于 `12` 个（与 `workspacePanel.attach` 一致），超出部分提示上限并跳过。
- **上传态与引用态联动**：
  - 在 `workspacePanel` store 增加 `uploading: Array<{ id: string; name: string }>` 状态；上传期间 `WorkspaceAttachments` 渲染带加载图标的临时芯片，此时输入栏发送按钮保持禁用（防止未上传完就提交）。
  - 单文件上传成功后：移除对应 `uploading` 项、调用 `workspace.attach({ name, path, revision })` 转为正式可定位芯片，并递增 `workspace.changed` 驱动右侧工作空间栏刷新 `/uploads/` 目录与存储配额条。
  - 单文件上传失败（如超大小、超配额、网络异常）时移除该 `uploading` 项并提示具体错误，不影响同批其他文件的上传结果。
- **发送与权限边界**：
  - 发送时复用既有 `NexusChatPage.vue` 的 `file_refs` 提交流程，不改变后端 `create_run` 契约；服务端 `resolve_references()` 继续按本人工作区与修订号重新校验。

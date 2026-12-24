# 工作区文件浏览器与对话快捷上传

## Requirements

### Requirement: 工作区上传支持原子自动去重命名
工作空间上传接口 `POST /api/v1/tenants/{tenant_id}/workspace/files/upload` MUST 支持可选查询参数 `auto_rename`（默认 `false`）。开启时在用户级变更租约内自动选取未占用的递增文件名（如 `name (1).ext`），避免并发冲突与覆盖既有文件。

#### Scenario: 快捷上传重名文件
- **WHEN** 用户向 `/uploads/report.pdf` 上传文件且 `auto_rename=true`，同时 `/uploads/report.pdf` 已存在
- **THEN** 服务端在用户租约内保存为 `/uploads/report (1).pdf`，原 `/uploads/report.pdf` 内容保持不变，响应返回新文件的路径与 `revision`

#### Scenario: 显式路径上传保持冲突语义
- **WHEN** 调用方未开启 `auto_rename`（或 `auto_rename=false`）且目标文件已存在
- **THEN** 服务端继续返回 `409 workspace_file_conflict`，不覆盖已有文件

### Requirement: 对话框快捷上传本地文件并自动引用
主对话输入栏（非嵌入紧凑模式、非只读自动化会话）MUST 提供本地文件上传按钮，并支持拖放和粘贴本地文件；上传完成后自动将 `/uploads/` 下的新文件挂载到当前待发送引用列表，随本轮消息通过 `file_refs` 提交。

#### Scenario: 通过输入栏上传并发送引用
- **WHEN** 用户点击输入栏回形针按钮（或拖放/粘贴本地文件）选择文件
- **THEN** 前端在输入框上方展示上传中芯片并暂时禁用发送，上传至 `/uploads/`（`auto_rename=true`）成功后转为正式引用芯片并刷新右侧工作空间栏；用户发送消息后，后端通过 `file_refs` 解析为 `/workspace/uploads/...` 供模型读取

#### Scenario: 上传超限或失败不阻塞已挂载引用
- **WHEN** 用户同时选择多个文件且其中某个文件超出大小或配额上限，或引用总数达到 12 个上限
- **THEN** 失败文件移除上传占位并给出明确错误提示，其余成功文件保留在待发送引用列表中，不丢失原输入文本

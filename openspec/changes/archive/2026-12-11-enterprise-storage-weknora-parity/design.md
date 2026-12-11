# Design: 企业存储引擎 WeKnora 对齐

## 参考实现

固定参考本地 `WeKnora/frontend/src/views/settings/StorageBackendSettings.vue`（仓库版本 `e1f9a6166`）：

- 标题下只有 `section-description` 一段说明；页面没有额外信息提示。
- 内置项只读；自定义项卡片可点击、可用 Enter/Space 打开编辑。
- 卡片三点菜单提供连接测试，自定义项额外提供编辑与删除。
- 添加卡片打开 `SettingDrawer`；抽屉按基本信息、连接配置和高级配置分区。
- 编辑时提供方和连接字段禁用；保存只更新名称。
- 抽屉左下提供连接测试，成功显示勾，失败显示叉。

Nexus 当前只实现 `local` 提供方，因此连接配置保留服务器目录路径，不显示 MinIO/S3/COS/OSS/TOS 字段或未实现模块。

## API 契约

### 提供方目录

`GET /api/v1/tenants/{tenant}/admin/knowledge/storage-backend-types` 返回能力目录中
`status=available` 的存储提供方字符串列表。当前固定为 `["local"]`，计划提供方不返回。

### 名称更新

`PUT /api/v1/tenants/{tenant}/admin/knowledge/storage-backends/{id}` 只接受 `name`。服务端
`update_storage_backend` 只更新名称和 `updated_at`，不修改提供方或目录配置。创建与更新都检查同企业同名冲突。

### 草稿测试

`POST /api/v1/tenants/{tenant}/admin/knowledge/storage-backends/test` 接受 `provider` 与 `config`，
不要求名称且不持久化。服务端要求企业管理员、提供方在能力目录中 `available`、部署策略允许本地目录，
并实际打开存储后执行 `ping`。已保存测试继续使用
`POST /api/v1/tenants/{tenant}/admin/knowledge/storage-backends/{id}/test`；内置后端映射到部署配置的本地目录。

## 前端状态

- `rows` 保持服务端顺序，派生内置项与企业项；内置项只读。
- `openCreate` 预填第一个可用提供方与空目录；`openEdit` 回填名称、提供方和目录，提供方与目录输入禁用。
- `lastTestOk` 在名称、提供方或目录变化时清空；异步请求使用 `epoch` 防止企业、身份或权限切换后旧响应覆盖。
- 卡片副标题显示 `LOCAL · 本地存储`，不显示服务器目录；目录只在管理员编辑抽屉中只读回显。
- 保存创建时提交 `name`、`provider`、`config.root`；编辑只提交 `name`。

## 错误与安全

- 目录路径不会出现在卡片列表；页面只在管理抽屉中回显，且不可编辑。
- 草稿与已保存测试只返回稳定、截断且不含密钥的错误消息。
- 删除继续由知识库引用保护；内置项不能删除或编辑。
- 部署策略拒绝企业配置本地目录时，创建和草稿测试返回可读错误，不写数据库记录。

## 兼容性

更新接口只接受名称；旧客户端若发送 `provider` 或 `config`，Pydantic 默认忽略未知字段，
不会修改已保存配置。创建客户端改为显式输入对象，唯一调用方同步更新。

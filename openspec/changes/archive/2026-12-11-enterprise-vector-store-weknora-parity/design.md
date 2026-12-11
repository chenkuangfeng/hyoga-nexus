# Design: 企业向量库 WeKnora 对齐

## 参考实现

固定参考 `WeKnora/frontend/src/views/settings/VectorStoreSettings.vue`（本地仓库版本 `e1f9a6166`）：

- `envStores + userStores` 顺序渲染卡片；`env` 使用只读底色且没有菜单。
- 企业项卡片可点击、可用 Enter/Space 打开，三点菜单只有编辑和删除。
- 添加卡片打开 `SettingDrawer`；抽屉标题使用引擎 logo，副标题显示引擎显示名。
- 新建分为基本信息、连接信息和高级索引三段；索引字段默认折叠。
- 新建抽屉左下有连接测试，成功后显示勾，失败后显示叉；字段变化清除旧结果。
- 编辑只允许改名称，引擎、连接和索引以只读列表回显，并显示不可变说明。
- 字段必填有星号；布尔字段直接使用开关；敏感字段使用密码输入。

## API 契约

### 更新

`PUT /api/v1/tenants/{tenant}/admin/knowledge/vector-stores/{id}` 只接收 `name`。服务端
`update_vector_store` 只更新名称和 `updated_at`，不再重新加密、探测或替换连接/索引配置。

### 草稿测试

`POST .../vector-stores/test` 使用独立 `VectorStoreTestInput`：`engine`、`connection_config`、
可选 `index_config`。请求不需要名称；仍要求企业管理员、能力目录 `available` 和网络出口策略通过。

### 创建

`POST .../vector-stores` 在写入前打开索引并执行 `ping`。连接失败返回 422
`invalid_configuration`，不创建数据库记录。探测成功后再执行同名、同端点与同索引冲突检查并落库。

端点归一化使用 `addr`、`url`、`dsn`、`host`，只比较主机、端口和必要路径，不返回或记录密钥。
索引身份按引擎比较：PostgreSQL `schema`，Qdrant/Milvus `collection_prefix`，Elasticsearch
`index_prefix`。同名由现有唯一约束兜底。

## 前端状态

- `rows` 保持服务端顺序，派生 `envRows` 与 `userRows`；内置项为只读。
- `openCreate` 只预填必填默认值和布尔默认值，连接字段显示默认占位；索引默认值不主动写入，
  折叠时提交 `{}`。
- `openEdit` 复制服务端返回的脱敏配置用于只读回显，提交只发送名称。
- `lastTestOk` 在引擎或连接配置变化时清空；异步请求继续使用 `epoch` 防止身份、企业或权限切换后旧响应覆盖。
- 页面保留 Nexus 特有的能力目录提示和 `planned` 引擎列表，但不改变 WeKnora 的卡片与抽屉结构。

## 错误与安全

- 连接探测失败把稳定的 `VectorStoreError` 信息截断后作为可读错误返回，不包含配置中的密钥。
- 端点展示仅输出主机与端口；PostgreSQL DSN、密码和 API Key 不进入卡片文本。
- 删除仍由知识库引用保护；编辑不再接受连接或索引配置，避免绕开不可变语义。
- 密钥继续按记录 ID 加密，列表继续返回掩码。

## 兼容性

旧客户端若在更新请求中继续发送 `connection_config`/`index_config`，Pydantic 默认忽略未知字段，
不会报错但也不会修改配置。浏览器回归与后端测试改为新的名称-only 载荷。

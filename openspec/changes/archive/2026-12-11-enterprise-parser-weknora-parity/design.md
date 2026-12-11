# Design: 企业解析引擎 WeKnora 对齐

## 参考实现

固定参考 `WeKnora/frontend/src/views/settings/ParserEngineSettings.vue`（本地仓库版本 `e1f9a6166`）：

- 引擎卡片按固定顺序展示，整张卡可点击打开 `SettingDrawer`；徽章为本地化名称首字母。
- 卡片状态为可用/不可用；不可用原因通过 tooltip 展示。
- 抽屉头部使用同一 monogram，副标题显示引擎说明和官方文档链接。
- 内容依次为支持文件类型、状态信息（内置解析）、按引擎分区的配置表单。
- 有可校验配置的引擎在左下角显示“测试连接”，成功/失败使用图标和状态文案。
- 服务端提供 `POST /system/parser-engines/check`，使用当前草稿参数探测而不保存。

## API 契约

### 目录

`GET /api/v1/tenants/{tenant}/admin/knowledge/parser-engines` 保持现有条目结构，并增加：

- `docreader_addr`：Nexus 固定为 `in-process`。
- `docreader_transport`：Nexus 固定为 `process`。
- `connected`：内置解析是否可用，当前为 `true`。
- 可选查询参数 `check=true`：仅 owner/admin 可请求；对已填写必要配置的外部引擎执行实际探测。

目录条目继续使用 WeKnora 字段名：`Name`、`Description`、`FileTypes`、`Available`、`UnavailableReason`。

### 草稿探测

`POST /api/v1/tenants/{tenant}/admin/knowledge/parser-engines/check` 接收与保存接口相同的配置对象：

- owner/admin 才能调用；未知配置键返回 422。
- `******` 密钥表示沿用当前已保存的密钥；空密钥表示本次未提供；明文只用于本次探测，不保存。
- 返回与目录接口相同的 `data`、`docreader_addr`、`docreader_transport`、`connected`。
- 探测逻辑对齐 WeKnora：MinerU 检查 `/v1/health` 或旧版 `/docs`，MinerU Cloud 使用空文件批次请求识别 401/403，PaddleOCR-VL 使用 `GET /layout-parsing` 判断 5xx，PaddleOCR-VL Cloud 只验证 Token 是否存在。

### 保存

`PUT .../parser-engine-config` 仍为全量替换，密钥加密与脱敏规则不变。保存前的前端确认和显式清除语义保留。

## 前端状态

- `engines` 保存服务端目录顺序，`sortedEngines` 按固定 `ENGINE_ORDER` 排序。
- `snapshot` 是服务端脱敏配置，`draft` 是 `默认值 + snapshot` 的编辑副本，密钥字段初始为空。
- `baseline` 是默认值合并后的提交载荷，`dirty` 只比较真实编辑，避免默认值导致“永远可保存”。
- `checkMessage`/`checkOk` 只属于当前草稿；任何字段变化清除旧结果。
- `epoch` 绑定企业、账号、权限与上下文版本；切换后旧读取、旧探测、旧保存回执全部丢弃。
- 保存成功后关闭抽屉、刷新目录并保留页面成功提示；目录刷新失败与保存失败分开呈现。

## 差异与安全

- WeKnora 的内置引擎是 DocReader；Nexus 的 `builtin` 是进程内解析。页面保留状态区块但显示“进程内”，不伪造远端地址或 gRPC 状态。
- WeKnora 页面未展示密钥清除入口；Nexus 继续在密码框下提供“清除已保存密钥”，满足只写密钥的完整生命周期。
- 探测错误只返回稳定的引擎说明，不包含密钥、完整端点凭据或响应正文中的敏感内容。
- 目录探测仅管理端按需触发，工作台继续使用不探测的快速目录。

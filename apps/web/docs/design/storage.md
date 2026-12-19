# 存储、解析与沙箱配置

## 企业存储与向量库入口隔离

工作台不再导入 StorageBackendSettings/VectorStoreSettings。固定 MIGRATED_ENTERPRISE_SECTIONS 注册表为旧部门、成员、存储与向量库书签提供标题、说明和 企业管理目标；hasOwnProperty 检查防止继承属性成为目标。Settings 保留旧 section 值，并对迁移说明绕过原写页面的角色与能力门槛，说明本身只消费身份 entries，不请求或写入配置。EnterpriseSectionMoved 链接随当前身份变化，不自动跳转，成员旧书签仍提供独立审计入口。

core 的 KBStorageSettings/KBVectorStoreSettings 继续通过真实目录适配器读取可用配置，现有绑定与快捷调用保留。共享适配器和文案不是旧页面的独占资源，不随治理页删除。

## Sandbox 表单的模板状态桥接

`SandboxConfigEditorDrawer.vue` 的 Cube、E2B、Docker 配置和已存密钥标记仍由原来的 reactive 对象管理。模板通过 `connectionForms` Ref 容器读取这些同一代理，使条件分支的模板类型生成与 Vue 自动解包一致；脚本侧校验、密钥占位处理和载荷收集继续读取原对象，不复制表单状态或增加提交字段。

## 企业解析配置

Admin ParserPage 通过 core enterprise-parsers 客户端读取规范管理路径的目录及脱敏配置，owner/admin 角色与服务端写入授权一致。页面沿用 WeKnora 的固定顺序引擎卡片、可用状态 tooltip、SettingDrawer、文档入口、文件类型 chips 和分引擎表单。管理端目录读取使用 `check=true` 实际探测外部引擎；抽屉内的连接测试调用 `POST parser-engines/check`，使用当前草稿并复用已保存密钥，不持久化结果。内置解析显示为 API/worker 进程内执行，不伪造 DocReader 或 gRPC 连接。

PUT 仍是全量替换：合并服务端快照，保留兼容字段，已保存密钥使用六星占位保留或明确删除，布尔值以三态处理。`mineru_tier`、自托管 `mineru_enable_ocr` 等服务端已接受的字段按 WeKnora 表单保留或提交。外部探测对齐 WeKnora：MinerU 先查 `/v1/health` 再回退 `/docs` 并验证 V1 API Key，MinerU Cloud 用空批次检查 401/403，PaddleOCR-VL 用 `GET /layout-parsing` 判断 5xx，PaddleOCR-VL Cloud 只验证 Token 是否存在。

保存确认与请求绑定身份代次；切换企业、账号、角色、权限上下文或卸载清空草稿，迟到响应失效。一次性新密钥提交时从表单清除，回执必须脱敏，保存结果与后续目录刷新分别反馈。MIGRATED_ENTERPRISE_SECTIONS 将 parser 旧入口映射到独立 Admin `/parsers`，不自动跳转。

### 沙箱引擎配置

企业管理端参照 WeKnora 的 SandboxSettings 与 SandboxConfigEditorDrawer，提供类型页签、搜索、状态卡片、更多菜单和共享 SettingDrawer 编辑器。基本信息、连接参数、资源与超时、高级参数按引擎动态展示。企业 owner/admin 与平台管理员均可新增、编辑和删除共享配置。编辑失败显示刷新与检查提示，保存后打开运行详情，衔接现有连接验证及供应商配置。界面通过配置修订号防止覆盖其他管理员的更新，企业切换时关闭编辑器并忽略过期请求结果。

沙箱配置编辑器使用 SettingDrawer 固定底部反馈区展示保存失败，按 HTTP 状态区分权限、修订冲突、参数与服务故障，保留输入供修正重试；保存条件未满足时显示说明。错误不直接回显原始服务端内容。

沙箱引擎 local 表单沿用 WeKnora `SandboxConfigEditorDrawer.vue` 的布局；local 表示 Worker 当前环境直接执行，隐藏不适用的网络、cgroup、CPU、内存和 PID 限额字段，保留超时、环境转发与依赖构建参数，不要求隔离验收或开发认证。

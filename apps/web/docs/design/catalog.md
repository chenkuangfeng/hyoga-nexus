# 管理端菜单、发布集成与 WeKnora 对照

## 管理端设置目录与界面来源

导航数据位于 `enterprise/src/navigation.ts`。侧栏按 配置（模型、知识库、工具、智能体）、空间（企业空间、企业策略）、发布集成（MCP服务、IM 集成）、数据与扩展（向量引擎、解析引擎、存储引擎、沙箱引擎、知识图谱）、权限（企业组织、用户、角色）、系统（系统设置、运行状况、审计日志） 排列，复用本地 WeKnora `SettingsModalShell.vue` 的分组标题、直属链接和高亮样式。

WeKnora e1f9a6166 `Toolbox.vue` 的技能与 MCP 注册职责拆分保留，MCP endpoint 属于发布集成。用量从系统设置进入，渠道位于智能体卡片菜单，投稿审核位于技能管理内，长期记忆位于企业空间。过滤后隐藏空菜单，业务写入仍由服务端授权。

分组标题及菜单行的字重、间距和状态来自 components/SettingsModalShell.vue，外层继续使用已确认的工作台式折叠侧栏与底部账户区。折叠后分组显示分隔线，菜单保留可访问名称与悬停提示。菜单名称按业务明确企业空间与企业策略，企业微信保留产品名；页面说明明确真实作用域。

| 管理页面 | 固定版本来源 | 必要适配 |
| --- | --- | --- |
| ParserPage | views/settings/ParserEngineSettings.vue | 保留实际服务端四组参数、密钥三态与全量配置确认；状态区分可用、不可用与规划中，不可用只影响该引擎，卡片同行为等高网格 |
| StoragePage | views/settings/StorageBackendSettings.vue | 保留卡片、新增卡片、更多操作与配置抽屉；提供方顺序与字段条件读取服务端目录，动态渲染基本、连接和高级字段，编辑只改名 |
| VectorStoresPage | views/settings/VectorStoreSettings.vue | 保留提供方卡片、键盘打开、三点菜单、添加卡片与 SettingDrawer 三段布局；新建测试不要求名称并显示成功/失败图标，高级索引可折叠；编辑只改名，引擎/连接/索引只读回显。字段读取服务端能力目录，仅展示可用引擎，内置项只读 |

三页的 .reference.less 保留对应原版卡片样式；只对 grid 最小宽度作窄屏适配。provider-card.less 与原 SVG/查找工具抽入 core，工作台保留兼容导出入口，两应用不互相引用源码。原版不存在的 Nexus 管理能力保留现有设置组件，不伪造上游页面或服务端操作。后续所有来源于 WeKnora 的页面调整也须先阅读对应原文件，并记录必要差异。

企业向量库的创建由服务端在落库前实际探测连接，失败不创建记录；更新接口只接受名称，连接与索引配置创建后不可变。PostgreSQL 与 Milvus 的用户名、密码分别输入，旧 `dsn` / `token` 配置继续兼容；页面仍保留 Nexus 的能力目录与管理员权限校验。

## 发布集成与工具箱

IM 集成由发布集成导航进入，按 WeKnora `IMChannelPanel.vue` 和 `channel-panel-list.less` 展示智能体选择、计数、渠道卡片与新增抽屉。列表与审核访问企业渠道接口，新增访问智能体渠道接口并选择已有的企业微信应用。MCP 发布沿用 WeKnora `McpServerIntegrationSettings.vue` 的卡片、配置与接入两步抽屉及 `mcpServerIntegration.ts` 的客户端示例。企业端与工作台共用 `EndpointToolCards`，按工具计数。旧端点按已授权操作回显，未切换的卡片保留原白名单，启停保留菜单确认。创建或轮换后仅在当前抽屉显示令牌，重新打开时 HTTP JSON 使用占位符。Claude Code 与 stdio 示例始终使用占位符，避免明文进入命令历史或进程参数。工具箱按 WeKnora `Toolbox.vue` 组织标题和标签栏，技能和 MCP 接入各自的新增按钮、搜索与计数，内置工具继续使用企业工具目录接口。

企业知识库和智能体共用 WeKnora 的 `ResourceSortControl.vue`，按后台返回的创建时间、更新时间及名称组织列表。数据扩展的解析、向量和存储沿用各自 WeKnora 设置页，Nexus 图存储复用配置卡片和新增卡片形态。模型编辑器沿用 `ModelEditorDialog.vue` 的类型选择、接入分区及底部测试区。源码与许可见 [WeKnora 声明](../weknora-license.txt)。

当前企业管理页面覆盖 Nexus 已提供的服务端能力。与本地 WeKnora 的完整差异包括可写全局模型目录及 Ollama、WeKnoraCloud 来源，知识库和智能体目录的跨空间、收藏与最近访问，发布集成的网页嵌入、外部 API、CLI 和浏览器扩展，以及设置内的沙箱基础设施注册与搜索服务商管理。IM 目录可创建企业微信应用渠道或为当前用户的个人智能体扫码绑定微信，并处理企业审核。其他平台需各自的接入契约和身份能力。

### 菜单与接口映射

对照本地 WeKnora `e1f9a6166`。下表记录可对应的原版交互、Nexus 接口和仍存在的差异。

| 入口 | 本地 WeKnora 来源 | Nexus 接入及差异 |
| --- | --- | --- |
| 模型 | `ModelSettings.vue`、`ModelEditorDialog.vue` | 类型、卡片、单表单新增与编辑、复制、删除、探测和调试使用企业模型接口。可写全局模型目录和本地及云来源需要系统能力。 |
| 知识库 | `KnowledgeBaseList.vue`、`KnowledgeBaseEditorModal.vue` | 企业目录、内容及维护使用知识库接口。原版跨空间、收藏与最近访问待补。 |
| 工具 | `Toolbox.vue`、`SkillSettings.vue`、`McpSettings.vue` | 标签内的内置工具、技能和 MCP 注册已接入。浏览器连接入口未纳入侧栏。 |
| 智能体 | `AgentList.vue`、`AgentEditorModal.vue` | 目录、排序、编辑发布和受众经企业智能体接口。原版跨空间、收藏与最近访问待补。 |
| 企业空间 | `TenantInfo.vue`、`MemoryWorkspaceSettings.vue` | 企业资料、策略范围内的长期记忆使用企业接口。 |
| 企业策略 | `TenantInfo.vue`、`AssistantSettings.vue` | 参考空间治理设置行，治理字段由 Nexus 企业策略定义。 |
| MCP服务 | `McpServerIntegrationSettings.vue` | 原版卡片和抽屉承载端点创建、更新和令牌轮换。工具与权限范围由 Nexus 决定。 |
| IM 集成 | `IMChannelPanel.vue` | 原版四步与卡片已接入企业微信 Webhook 和个人微信扫码。文件存储沿用智能体配置。其他平台、通道级文件转存、输出和会话模式待接入。 |
| 向量引擎 | `VectorStoreSettings.vue` | 核验引擎选择、配置抽屉、测试与已连通的向量存储接口。 |
| 解析引擎 | `ParserEngineSettings.vue` | 核验配置卡片、授权、保存确认及密钥保留。 |
| 存储引擎 | `StorageBackendSettings.vue` | 新增卡片、动态配置抽屉、草稿测试与名称-only 更新对齐原版；提供方顺序和字段条件来自服务端 `storage-backend-types` 目录。 |
| 沙箱引擎 | `SandboxSettings.vue`、`SandboxConfigEditorDrawer.vue` | 类型标签、搜索和档位卡片读取管理端 `sandboxes` 接口。配置抽屉展示执行能力、运行策略和验收，企业 owner/admin 与平台管理员可暂停档位或调整超时。Docker daemon 和 SSH 主机身份由部署配置管理；企业 owner/admin 与平台管理员在抽屉维护供应商模板、域名、版本与加密密钥，验证网关能力和策略摘要，并查看实例和重试回收。连接验证与隔离验收分别展示。 |
| 知识图谱 | `VectorStoreSettings.vue` 的后端卡片 | 本地 WeKnora 无独立图存储后台对应页，接入 Nexus 图存储接口。 |
| 企业组织 | `OrganizationSettingsModal.vue`、`TenantMembers.vue` | 企业组织树、子组织和同步来源由 Nexus 组织接口定义。 |
| 用户 | `TenantMembers.vue`、`UserManagement.vue` | Nexus 企业成员、邀请和组织归属使用企业权限和成员接口。 |
| 角色 | `TenantMembers.vue` 的成员角色操作 | Nexus 单独维护自定义角色和受众授权，使用角色接口。 |
| 系统设置 | `GeneralSettings.vue` | 设置行管理主题和二级编辑方式。 |
| 运行状况 | `RuntimeQueues.vue` | Nexus 页面读取并解除阻塞会话，原版队列管理能力待映射。 |
| 审计日志 | `SystemAuditLog.vue` | 通过企业审计接口筛选事件，范围随企业权限变化。 |

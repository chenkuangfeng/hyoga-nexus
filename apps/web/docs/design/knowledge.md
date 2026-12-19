# 企业知识库、文档与上传

## 企业知识库目录、编辑与管理员指定

`enterprise/src/views/knowledge` 以组合函数管理原生目录、目标及内容管理员，`core/api/enterprise-knowledge.ts` 校验现有原生知识库与管理员 DTO。只显示所属企业的 enterprise 记录，拒绝不一致的共享标记与重复记录；不通过旧适配器推断归属或管理权限。成员列表独立加载且受 `members:manage` 限制，列表失败不影响已成功加载的管理员撤销。新增使用完整服务端响应，撤销后重读，区别写入失败与写入成功后刷新失败。`KnowledgeContentPage.vue` 按库类型组合文档、FAQ、Wiki 管理，`core/api/enterprise-knowledge-content.ts` 对相同后端契约做运行时响应校验；企业、用户、目标、管理权限和卸载代次阻止迟到结果污染页面，Wiki 编辑提交版本号以展示并发冲突。知识库卡片通过同一客户端调用显式企业路径 DELETE，权限及代次守卫保护确认和回执，成功后重新读取目录。完整设置编辑器中的共享面板沿用组织共享 API，新增和改级别由服务端校验 tenant 可见范围及 `external_sharing`，撤销现有共享仍可执行。当前尚未迁移批量导入导出、标签/目录、分块预览、Wiki 修订历史；共享空间端完整业务验收仍待 E2.8。

身份代次、查询代次与目标代次阻止旧确认和迟到结果污染当前企业；提交中锁定重复写入与目标切换，身份变化仍立即清理状态。完整知识库编辑器及其真实依赖位于 `core/src/components/knowledge-editor/`，通过宿主注入导航、作用域代理隔离异步请求。工作台保留个人创建与设置导航；管理端使用现有企业创建/更新接口，保存时合并原生 settings 快照和未知配置并单次 PATCH，存储/向量绑定只读。创建后读取失败可重试同一 ID。目录受众面板通过现有接口维护成员及部门范围，分别按 `members:manage`、`org:manage` 读取候选；不可读类别原样保留，智能体绑定冲突由服务端拒绝。管理员操作继续按资源权限控制。卡片/面板沿用后台设计，选择目标后将焦点移到管理员区，窄屏表格仅内部滚动。内容页面复用文档/FAQ/Wiki 原生接口，按类型显示 CRUD、上传下载和重新索引能力；版本冲突提示要求重载后重编辑，系统 Wiki 页面只读。管理外壳进入 600px 以下自动收起侧栏，保留手动展开和独立桌面偏好。知识库删除/共享治理仍未完成。

知识库编辑器的类型与索引分层按“类型只决定数据形态，索引只决定召回结构”收敛。新建固定提交 `type: document`，编辑既有 FAQ/Wiki 时保留后端类型且不发送类型变更；FAQ 导航、索引方式与表单从编辑器移除，既有 FAQ 条目继续走内容页原生接口。RAG 勾选由 `vectorEnabled || keywordEnabled` 推导，切换时同时写入两个字段；Wiki 与图谱独立开关，至少保留一种。只有向量通道校验 Embedding 模型，`_check_settings` 的约束相应放宽为 `vector || keyword || wiki || graph`。图谱继续使用 `mode/store/model_id/entity_types/relation_types/instructions/language` 协议：`mode` 是构建算法（实体关系图谱、LightRAG、GraphRAG），`store` 是图存储（内置或已登记 Neo4j），不在两者之间做三选一；Microsoft GraphRAG 的 `language` 默认 `Chinese`。该分层参考 WeKnora `GraphSettings.vue`，并对照 RAGFlow `parser_config.graphrag` 的 `method`、`entity_types` 与 `use_graphrag`，以及其 Light/General/NER 提取方法和社区报告说明；Nexus 不新增 RAGFlow 的 NER 方法或社区参数契约，避免与现有后端流水线不一致。

管理端 `/models` 使用 `core/src/api/enterprise-models.ts` 校验企业路径下的模型设置 DTO，并过滤个人 Provider。页面按 `models:manage` 控制访问；服务端继续负责不可变版本、默认值类型匹配、密钥加密与停用治理。身份/企业/权限变化会作废旧请求。

管理端 `/mcp-endpoints` 复用 `core/api/enterprise-connections.ts` 的企业路径 API 和严格 DTO 解析，使用 `tools:manage` 权限上下文；令牌明文仅保存在页面临时状态，身份、企业或权限代次变化会作废请求并清空秘密。知识库选项以名称呈现，提交稳定 ID；端点执行期的白名单与访问范围仍由 MCP 服务端复核。

MCP 客户端服务目录的交互实现位于 `core/components/mcp-admin/`，工作台工具箱通过兼容薄宿主接入，管理应用用独立 `/mcp-services` 页面组合；管理员权限由宿主服务端上下文注入，非管理成员的工作台保留只读目录。新工具发现后关闭启用状态；每个工具可设置风险和调用审批，降低风险前由界面确认、服务端保留观察风险并计算最终级别。存储配置与工作台产物隔离仍待后续。

## 知识库文档目录和上传

员工工作台和企业管理端复用 `core/src/views/knowledge/KnowledgeBase.vue`，并共用 `core/src/components/knowledge/documents/` 中的目录布局、树、新建目录弹窗、文件选择器和上传确认弹窗。目录树及选择器沿用 WeKnora e1f9a6166 的同名组件，上传确认沿用其 `views/knowledge/components/UploadConfirmDialog.vue` 和 `FolderPickerMenu.vue`。确认前可增删文件及调整目标目录，传输保留本地文件夹名称和相对路径。两端使用同一套上传与解析任务队列；`scope` 只决定任务面板返回路径和模型设置跳转，企业或知识库等作用域变化时丢弃待确认批次。企业 Wiki 从「文档」标签进入源文件管理。手动创建目录可保存没有文件的目录，浏览器文件夹选择传入包含文件的路径。

共享内容页的标题行按 WeKnora `KnowledgeBase.vue` 组合面包屑、分隔符和 `secondarycontainer` 分段页签，描述与 Wiki 来源提示依次置于标题下方；上传进度不再占用页头，而是使用右下角任务面板显示目的地、当前文件、总进度和批次计数。上传确认弹窗统一沿用 WeKnora `UploadConfirmDialog.vue` 的 `92vw / 1160px / 85vh / 750px` 外壳及左侧文件区、设置导航、右侧内容区和页脚，两端都可查看并调整本次解析覆盖；窄屏沿用参考实现的堆叠规则，关闭按钮保留品牌色焦点轮廓。企业作用域下知识库切换只列出企业库，面包屑和 FAQ 导航使用 `/knowledge/:kbId/content`，设置按钮交给企业管理目录处理。

知识库内容页按索引策略提供双页签。仅启用 Wiki 时显示 `?tab=wiki` 和 `?tab=graph`，后者直接打开 Wiki 页面关系图；
启用图谱或 GraphRAG 时显示 `?tab=entities` 和 `?tab=graph`，实体页保留实体、关系、分段、社区和状态五个子页签，
图谱页使用独立的 `KnowledgeGraphView.vue` 只展示关系画布。同时启用 Wiki 和图谱时显示 Wiki、实体和图谱三个入口，
Wiki 内部仍以 `wiki_view=graph` 保留页面关系图。旧 `entity-graph` 地址映射到实体页，Wiki-only 的 `graph` 地址保持为
页面关系图。图谱浏览页不再显示快照延迟和画布截断提醒，构建错误与产物缺失仍在实体页的状态中诊断。

Wiki 状态抽屉读取 `/wiki/stats` 与 `/wiki/tasks`，页面和面包屑的 loading 均以 `is_active` 为准；页面打开或收到
Wiki 数据变更时做短时探测，发现 pending 后转为 5 秒轮询，空闲即停止。GraphRAG 状态页读取 `/graph` 的
`ready/latest/history`，构建中每 5 秒刷新，停止后不再轮询。两端路由守卫通过
`core/src/utils/knowledgeNavigation.ts` 识别同一内容页的 `tab/slug/wiki_view/knowledge_id/editor` 变化并直接放行，
避免页签切换触发整页鉴权或权限重载。

`KnowledgeGraphBrowser.vue` 采用左侧 150px 竖向页签和右侧内容区，页签上方不再渲染摘要、刷新、重建或构建错误。
状态页按 Wiki 状态抽屉的标题、指标卡、最近任务和详情层级组织，刷新与重新构建仅在状态页出现。最近任务表支持行点击
和“详情”按钮打开任务抽屉；抽屉从当前 `history` 按任务 ID 派生，轮询更新时自动刷新元数据和进展时间线。旧任务缺少
`progress.events` 时显示空状态。

GraphRAG 实体页只加载实体、关系、分段和社区的列表与详情，不读取概览或渲染关系画布；状态轮询仅在 `ready.id` 改变
或用户手动刷新时重载当前列表。独立图谱页保留概览的加载、失败和请求代次状态，迟到的旧响应不得覆盖新查询；失败提示
可重试，不转换为空图谱。重建期间画布继续使用上一份 `ready` 快照，待新快照就绪后再切换。

文档列表和卡片复用 Web core 的 `DocumentListView.vue`、`DocumentCardView.vue` 及其文件图标、操作菜单和空状态，源自 WeKnora e1f9a6166 的 `views/knowledge/components/` 同名视图。共用工具栏处理目录面包屑、搜索和视图切换，两端读取同一个浏览器视图偏好。标签编辑、解析轨迹、下载、重试、重新索引和删除均由共享页面根据服务端 `can_edit` 展示，企业端不再维护第二套内容页。

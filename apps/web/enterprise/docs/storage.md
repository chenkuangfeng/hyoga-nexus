# 文件、向量、图谱和解析引擎

## 企业文件存储

`/storage` 按 `enterprise_kbs:manage` 提供当前企业文件存储目录，卡片、三点菜单、添加卡片与抽屉严格沿用 WeKnora `StorageBackendSettings.vue`。标题下只保留一段描述；提供方按 `local, minio, cos, tos, s3, oss, ks3, obs` 顺序展示，字段由服务端类型目录动态生成，不显示计划项或额外说明。内置项只读且没有编辑/删除动作；企业项可点击或用 Enter/Space 打开，三点菜单提供连接测试、编辑和删除。

新建抽屉按类型目录分为基本信息、连接配置与高级选项。MinIO 支持 `remote` / `docker` 模式，`docker` 模式隐藏远程连接字段并从 `MINIO_*` 环境变量读取 Endpoint、Access Key 与 Secret Key；其余提供方显示对应的 Endpoint、Region、Access Key、Secret Key、Bucket、App ID、路径前缀、SSL、Path Style 或临时桶字段。密码字段使用密码输入，条件字段按配置显隐与校验。左下连接测试使用当前草稿且不落库，成功/失败以图标反馈；保存时服务端实际探测连接，失败返回 422 且不落库。编辑只允许修改名称，提供方和连接配置禁用，保存只提交名称。

本地存储使用相对 `path_prefix`，部署目录来自 `[knowledge].data_dir/files`，卡片只显示前缀而不是服务器目录；既有 `root` 配置继续兼容。Access Key 与 Secret Key 在服务端按记录加密，列表回显脱敏值。被知识库引用的后端不能删除。

代码位于 `src/views/storage/StoragePage.vue`，运行时校验客户端位于 `core/src/api/enterprise-storage.ts`。服务端提供结构化提供方目录、名称-only 更新与草稿测试接口，创建/更新/删除仍由服务端管理角色、能力目录和部署策略校验。

## 企业向量库

`/vector-stores` 按 `enterprise_kbs:manage` 提供企业向量库目录、动态配置、创建测试、名称编辑和删除，卡片与抽屉严格沿用 WeKnora `VectorStoreSettings.vue`。内置项只读且没有操作菜单；企业项可点击或用 Enter/Space 打开，三点菜单只提供编辑和删除。新建抽屉分为基本信息、连接配置和可折叠的高级索引，左下连接测试只要求引擎与必填连接字段并通过成功/失败图标反馈；保存时服务端再次实际探测连接，失败返回 422 且不落库。编辑只允许修改名称，引擎、连接和索引配置以只读列表回显。

表单只开放能力目录中 `available` 的引擎。PostgreSQL 与 Milvus 的用户名、密码分别输入；旧 `dsn` / `token` 配置仍可打开、测试和继续使用。创建会拒绝同企业内同名、同引擎同端点且同索引身份（Postgres `schema`、Qdrant/Milvus `collection_prefix`、Elasticsearch `index_prefix`）的重复配置。密钥由服务端脱敏回传；本地 SQLite 路径和私网地址仍受服务端部署策略限制。知识库正在使用的配置不能删除。

页面为 `src/views/storage/VectorStoresPage.vue`，类型化客户端为 `core/src/api/enterprise-vector-stores.ts`。服务端最终校验角色、目标地址、配置可用性、重复配置和连接探测；更新接口只接受名称。

## 图谱引擎

`/graph-stores` 按 `enterprise_kbs:manage` 展示内置图存储和当前企业已登记项；添加抽屉沿用文件存储页的 TDesign 表单，外部引擎选择默认 Neo4j。Microsoft GraphRAG 直接使用本地索引产物和 LanceDB。支持 Neo4j 登记、保存前连接测试、已保存连接测试及确认删除。密码只在当前表单内存中保存，列表不回显；服务端继续执行公网上游地址检查，知识库正在使用的图存储不能删除。

页面为 `src/views/storage/GraphStoresPage.vue`，运行时响应校验客户端为 `core/src/api/enterprise-graph-stores.ts`。服务端当前无编辑接口，因此本页不提供编辑操作。

工作台的 storage/vectorstore 旧治理书签与知识库“管理配置”快捷入口使用显式迁移说明指向本应用 `/storage`、`/vector-stores`；是否显示链接由当前身份的企业管理入口决定，具体操作仍经本应用权限和服务端复核。工作台知识库选择已有后端的能力继续保留。

## 企业解析引擎

`/parsers` 面向当前企业的 owner/admin，按 WeKnora `ParserEngineSettings.vue` 重构为固定顺序的引擎卡片与配置抽屉。目录返回内置解析的进程内连接元数据，并在管理端请求时实际探测 MinerU、MinerU Cloud、PaddleOCR-VL 和 PaddleOCR-VL Cloud。页面区分“可用”“不可用”“规划中”：可用表示配置完整且探测通过；不可用表示缺少配置、服务不可达或探测失败，只影响该引擎；规划中表示能力目录已登记但当前版本尚未实现。不可用原因可通过状态徽章 tooltip 查看，单个引擎不可用不代表知识库不可用。卡片网格使用等高行、固定状态行与最多两行描述，保证同一行卡片上下对齐。

抽屉展示本地化名称、说明、官方文档、支持文件类型和分引擎表单。左下角“测试连接”使用当前草稿调用 `POST /admin/knowledge/parser-engines/check`，不会保存配置；已保存密钥以六星占位复用。内置、纯文本和 AnyDoc 在进程内运行，不伪造外部 DocReader 连接。

密钥只写：留空保留、明确勾选清除、输入新值轮换。保存前确认，失败清空新密钥并保留普通草稿；保存成功与目录刷新失败分别反馈。布尔字段可回退服务默认值。账号、企业、角色或权限上下文变化后清空状态并作废旧确认和响应。

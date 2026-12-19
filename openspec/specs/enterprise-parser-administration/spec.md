## Requirements

### Requirement: 企业解析引擎管理严格沿用 WeKnora 交互
管理应用 SHALL 仅向当前企业 owner/admin 提供 `/parsers` 页面，并使用 WeKnora
`ParserEngineSettings.vue` 的标题、引擎卡片、状态徽章、`SettingDrawer`、支持文件类型和分引擎配置结构。
卡片 SHALL 按内置、WeKnoraCloud、简单、anydoc、MarkItDown、MinerU、MinerU Cloud、PaddleOCR-VL、
PaddleOCR-VL Cloud 的固定顺序展示；未列出的引擎按名称排序。不可用原因 SHALL 可通过 tooltip 查看。
页面 SHALL 区分“可用”“不可用”“规划中”：规划中表示能力目录已登记但当前版本尚未实现；不可用表示
缺少配置、服务不可达或探测失败。单个引擎不可用 SHALL NOT 被描述为整个知识库不可用。

#### Scenario: 查看引擎目录
- **WHEN** owner/admin 打开解析引擎页面
- **THEN** 页面显示加载状态，随后按固定顺序展示等高卡片、状态和描述；计划中引擎显示“规划中”

#### Scenario: 查看不可用原因
- **WHEN** 外部引擎缺少配置或探测失败
- **THEN** 卡片状态显示“不可用”，悬停可查看具体原因，页面说明该状态只影响该引擎

#### Scenario: 打开引擎配置
- **WHEN** 用户点击任一引擎卡片
- **THEN** 抽屉展示该引擎的 monogram、本地化名称、描述、文档链接、支持文件类型和对应表单

### Requirement: 解析引擎卡片等高展示
解析引擎清单 SHALL 使用等高网格与固定正文区域，使同一行卡片的标题、状态行和描述区域上下对齐；
描述 SHALL 最多展示两行并在超长时截断。

#### Scenario: 描述长度不同
- **WHEN** 同一行引擎卡片的描述或不可用原因长度不同
- **THEN** 卡片保持相同高度，状态行与描述起点对齐

### Requirement: 解析引擎配置保留密钥与身份边界
页面 SHALL 将密钥字段作为只写输入：已保存密钥只显示六星占位，留空表示保留，输入新值表示轮换，勾选清除才删除。
保存 SHALL 在确认后全量提交配置，并保留未在本页展示的服务端兼容字段。异步读取、探测和保存结果 SHALL
绑定当前企业、账号、权限与上下文版本，切换后不得覆盖新状态。服务端 SHALL 继续要求 owner/admin 才能保存。

#### Scenario: 轮换与清除密钥
- **WHEN** 管理员在已保存密钥的引擎中输入新密钥或勾选清除
- **THEN** 提交载荷包含新明文或删除该键；页面永不回显已保存明文

#### Scenario: 切换企业
- **WHEN** 管理员在保存或探测进行中切换企业、账号或权限
- **THEN** 旧响应被丢弃，抽屉、草稿和密钥输入被清空

### Requirement: 草稿连接测试不保存配置
服务端 SHALL 提供 owner/admin 专用的草稿探测接口，接收与保存接口相同结构的配置，合并已保存的脱敏密钥，
按引擎实际探测外部服务，且不得持久化。目录接口 SHALL 支持管理端按需探测，并返回内置解析的进程内连接元数据。
工作台目录读取 SHALL 不触发外部网络探测。

#### Scenario: 测试当前草稿
- **WHEN** 管理员在可配置引擎抽屉中点击测试连接
- **THEN** 页面使用当前表单值调用探测接口，显示成功或不可用原因，且数据库中的已保存配置保持不变

#### Scenario: 测试已有密钥
- **WHEN** 草稿中的密钥仍为六星占位
- **THEN** 服务端使用已保存且解密后的密钥探测，不把密文或明文写入响应

#### Scenario: 内置解析
- **WHEN** 管理员打开内置引擎或执行测试
- **THEN** 页面显示进程内可用状态和说明，不伪造 DocReader 地址或 gRPC 连接

### Requirement: 外部解析探测遵循 WeKnora 行为
MinerU 探测 SHALL 优先检查 `/v1/health`，旧版服务回退到 `/docs`；MinerU Cloud SHALL 使用空文件批次请求，
401/403 表示密钥无效；PaddleOCR-VL SHALL 使用 `GET /layout-parsing`，5xx 表示不可用；PaddleOCR-VL Cloud
SHALL 只验证 Token 是否存在。所有探测 SHALL 使用受控网络客户端、短超时，并返回不包含秘密的可读原因。

#### Scenario: 服务不可达
- **WHEN** 已配置的外部解析服务无法连接或返回不可用状态
- **THEN** 探测返回不可用及原因，页面清除旧成功状态并显示失败

#### Scenario: 计划引擎
- **WHEN** 目录返回能力目录中尚未实现的解析引擎
- **THEN** 页面只展示不可用状态，不提供保存或测试入口

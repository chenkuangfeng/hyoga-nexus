## MODIFIED Requirements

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

### Requirement: 解析引擎卡片等高展示
解析引擎清单 SHALL 使用等高网格与固定正文区域，使同一行卡片的标题、状态行和描述区域上下对齐；
描述 SHALL 最多展示两行并在超长时截断。

#### Scenario: 描述长度不同
- **WHEN** 同一行引擎卡片的描述或不可用原因长度不同
- **THEN** 卡片保持相同高度，状态行与描述起点对齐

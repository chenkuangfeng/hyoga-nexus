# Design: 知识库设置、索引与图谱策略

## 术语分层

- **索引策略**：文档解析、分块完成后，用什么结构建立可检索内容，以及回答问题时可走哪些召回通道。
- **RAG 检索**：向量索引 + 关键词索引，适合绝大多数文档检索。UI 将两者作为一个默认开启的 RAG 能力管理，
  提交时仍写入 `vector_enabled` 与 `keyword_enabled`。只有向量通道需要 Embedding 模型。
- **Wiki 索引**：使用对话模型把文档蒸馏为互链 Wiki 页面。能力目录当前标记为未验证，因此 UI 展示但不可开启。
- **图谱索引**：抽取实体与关系，支持实体查询、关系扩展、多跳检索和社区报告。
- **图谱构建方式**：实体关系图谱（`entity`）、LightRAG（`graphrag_light`）、GraphRAG（`graphrag_general`）；
  后两者沿用现有 `mode` 字段，GraphRAG 额外执行社区发现与社区报告。
- **图存储**：内置图存储或外部 Neo4j。Neo4j 是数据库，不是构建算法，不能与 LightRAG/GraphRAG 三选一。

## 前端模型

新建表单只发送 `type: document`。编辑请求继续由 `knowledgeEditorInput` 删除 `type`，既有 FAQ/Wiki 资源不会被改型。
知识库表单保留 `faqConfig` 仅用于读取兼容，但不再渲染、校验或写入；未知 settings 仍由快照合并保留。

RAG 勾选状态由 `vectorEnabled || keywordEnabled` 推导；切换 RAG 同时写入两者。Wiki 与图谱独立勾选。
至少保留 RAG、Wiki、图谱之一。需要 Embedding 的条件改为 `vectorEnabled`，与后端一致。

图谱表单继续使用现有 `mode/store/model_id/entity_types/relation_types/instructions` 协议，不新增数据库字段。
UI 文案映射：

| 构建方式 | mode | 说明 |
| --- | --- | --- |
| 实体关系图谱 | `entity` | 只抽实体与关系，成本最低 |
| LightRAG | `graphrag_light` | 实体关系抽取 + 邻近实体检索，成本与效果平衡 |
| GraphRAG | `graphrag_general` | 增加社区发现与社区报告，适合全局总结，成本最高 |

## 后端约束

`_check_settings` 的“至少一种索引”判断从 `vector || keyword` 扩展为 `vector || keyword || wiki || graph`。
Embedding 仍只在启用向量索引时必需；Wiki 校验合成模型，图谱校验抽取模型与图存储归属。

## 解析引擎

目录返回的 `UnavailableReason` 以“待实现”开头时展示“规划中”，否则展示“不可用”。页面顶部增加状态说明；
不可用原因继续通过 tooltip 展示。单个引擎不可用只影响该引擎，不影响知识库使用其他引擎。

卡片网格使用 `grid-auto-rows: 1fr`、卡片 `height: 100%`、正文固定最小高度与描述两行截断，保证同一行卡片等高。

## 兼容性

- 既有 FAQ 知识库仍可在内容页维护；编辑器不再提供 FAQ 设置，并在基本信息中显示兼容提示。
- 既有 Wiki 资源继续可读取；Wiki 索引能力不可用时只显示状态。
- 既有图谱配置无需迁移，`mode` 与 `store` 的旧值直接映射到新文案。


## 参考实现对照

- WeKnora `frontend/src/views/settings/ParserEngineSettings.vue`：卡片网格、状态徽章、配置抽屉和密钥三态；Nexus 沿用其信息层级，并补充“规划中”状态与状态说明。
- WeKnora `frontend/src/views/knowledge/settings/GraphSettings.vue`：图谱模式（entity / GraphRAG light / GraphRAG general）、图存储、抽取模型与实体/关系类型；Nexus 沿用协议，只把模式文案改为“构建方式”并明确 Neo4j 是存储。
- RAGFlow `web/src/interfaces/database/dataset.ts` 的 `parser_config.graphrag`：`method`、`entity_types`、`use_graphrag` 控制图谱提取；`community` / `resolution` 等参数承担社区与实体消歧。RAGFlow 的 Light / General / NER 是提取提示或抽取器选择，社区报告用于 GraphRAG 全局问题。
- 对照结论：Nexus 现有 `mode` 已覆盖 LightRAG、GraphRAG 和实体关系抽取，后端也已实现 Louvain 社区与社区报告；本次只收敛 UI 语义，不引入 RAGFlow 的 NER 抽取器或未落库的社区参数，避免前后端协议分叉。

## 推荐配置方案

### 方案 A：默认文档库（推荐）

| 配置 | 值 | 说明 |
| --- | --- | --- |
| 类型 | 文档 | 新建固定为文档，不再选择 FAQ |
| RAG | 开启 | 向量 + 关键词混合检索，需要 Embedding 模型 |
| Wiki | 关闭 | 需要额外对话模型调用，成本较高 |
| 图谱 | 关闭 | 需要抽取模型与图存储，构建成本最高 |
| 分块 | 默认 512 / 80 | 大多数文档可直接使用 |
| 适用 | 产品手册、制度、合同、工单 | 以片段检索和引用为主 |

### 方案 B：知识导航型文档库

| 配置 | 值 | 说明 |
| --- | --- | --- |
| RAG | 开启 | 保留原文片段召回 |
| Wiki | 开启 | 生成互链页面，适合按主题浏览；需配置 Wiki 合成模型 |
| 图谱 | 关闭 | 暂不需要实体关系查询 |
| 分块 | 标准粒度 | 避免 Wiki 页面过碎 |
| 适用 | 技术文档、培训材料、知识中心 | 既需要问答，也需要结构化阅读 |

### 方案 C：关系分析型文档库

| 配置 | 值 | 说明 |
| --- | --- | --- |
| RAG | 开启 | 原文证据与图谱结果互补 |
| 图谱构建方式 | LightRAG | 成本与效果平衡，默认推荐 |
| 图存储 | 内置图存储 | 无需外部服务，适合快速启用 |
| 抽取模型 | 对话模型 | 用于实体、关系与社区报告 |
| 实体/关系类型 | 按领域填写，留空由模型决定 | 类型越明确，抽取越稳定 |
| 适用 | 企业关系、供应链、项目关联 | 需要多跳与关联扩展 |

### 方案 D：全局总结型知识库

| 配置 | 值 | 说明 |
| --- | --- | --- |
| RAG | 开启 | 保留片段级证据 |
| 图谱构建方式 | GraphRAG | 增加社区发现与社区报告 |
| 图存储 | 内置或 Neo4j | 已有 Neo4j 运维体系时选 Neo4j |
| 抽取模型 | 能力较强的对话模型 | 社区报告质量取决于模型 |
| 实体/关系类型 | 明确领域类型 | 控制噪声与成本 |
| 适用 | 跨文档研究、行业分析、全局问答 | 构建成本最高，按需开启 |

### 图存储选择

- 首次启用、数据量中等：内置图存储。无需额外服务，与 LightRAG/GraphRAG 均可组合。
- 已有 Neo4j、需要独立备份/可视化/多系统共享：登记 Neo4j，再选择 LightRAG 或 GraphRAG。
- Neo4j 不是构建算法，不能替代 LightRAG/GraphRAG；选择 Neo4j 只改变图数据存放位置。

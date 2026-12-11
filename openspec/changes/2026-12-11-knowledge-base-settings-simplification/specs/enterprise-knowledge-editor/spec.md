## ADDED Requirements

### Requirement: 知识库类型固定为文档
企业知识库编辑器 SHALL NOT 在基本资料中展示知识库类型选择。新建知识库 SHALL 固定使用文档类型；
编辑既有资源 SHALL 保留其原有类型，不得因前端表单改型。

#### Scenario: 新建知识库
- **WHEN** 管理员打开新建知识库编辑器并保存
- **THEN** 创建请求使用文档类型，且基本资料没有问答或 Wiki 类型选项

#### Scenario: 编辑既有 FAQ/Wiki 资源
- **WHEN** 管理员编辑历史问答或 Wiki 知识库
- **THEN** 编辑器不修改资源类型，保存请求也不携带类型变更

### Requirement: FAQ 配置不再暴露
知识库编辑器 SHALL NOT 展示 FAQ 导航、FAQ 索引方式、FAQ 表单、FAQ 校验或 FAQ 提交字段，也不再从创建引导进入 FAQ 设置。
后端 FAQ 类型与检索能力 SHALL 保留；既有 FAQ 资源 SHALL 在内容页继续可维护，并在编辑器显示兼容提示。

#### Scenario: 打开历史 FAQ 知识库
- **WHEN** 管理员编辑既有 FAQ 知识库
- **THEN** 编辑器不显示 FAQ 设置，显示“问答类型已停止新建、既有内容仍可维护”的提示

### Requirement: 索引策略表达 RAG、Wiki 与图谱
基本资料 SHALL 使用“索引与检索策略”描述文档解析后的可检索结构，并分别说明 RAG、Wiki 与图谱能力。
RAG SHALL 作为向量与关键词混合检索的单一开关，默认开启；Wiki 与图谱默认关闭，三种能力 SHALL 可组合。
至少保留一种索引策略；只有开启向量索引时才要求 Embedding 模型。

#### Scenario: 默认配置
- **WHEN** 管理员新建知识库
- **THEN** RAG 开启，Wiki 与图谱关闭，并说明三者可组合而非互斥

#### Scenario: 仅开启 Wiki 或图谱
- **WHEN** 管理员关闭 RAG 但开启 Wiki 或图谱
- **THEN** 前端允许提交，后端按对应能力校验合成模型或图谱配置

### Requirement: 图谱构建方式与图存储分离
图谱设置 SHALL 分别展示构建方式与图存储。构建方式 SHALL 提供实体关系图谱、LightRAG 与 GraphRAG；
图存储 SHALL 提供内置图存储或已登记的 Neo4j。界面 SHALL 明确 Neo4j 是图数据库而非构建算法。

#### Scenario: 选择 LightRAG 与 Neo4j
- **WHEN** 管理员需要外部图数据库和轻量抽取
- **THEN** 可以同时选择 LightRAG 构建方式与 Neo4j 图存储，而不是在两者之间二选一

#### Scenario: 选择 GraphRAG
- **WHEN** 管理员需要跨文档全局总结
- **THEN** 选择 GraphRAG，并看到其包含社区发现与社区报告、构建成本更高的说明

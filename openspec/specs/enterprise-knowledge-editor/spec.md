## Requirements

### Requirement: 企业知识库完整设置编辑
管理应用 SHALL 复用与员工工作台相同的完整知识库编辑器，支持通过现有企业接口创建及编辑当前企业知识库。编辑器 SHALL 保留加载时的原生 settings 扩展配置，单次提交设置变更；已绑定的类型、存储后端和向量库 SHALL 只读。知识库管理页面 SHALL 允许通过现有受众接口为 scoped 库指定成员和部门，并 SHALL 保留调用者无权读取的受众类别。所有读取与写入 SHALL 校验企业归属和管理权限，并在身份、企业、目标变化或卸载后使旧异步操作失效。

#### Scenario: 创建后继续设置
- **WHEN** 管理员创建企业知识库成功
- **THEN** 编辑器使用响应中的同一知识库 ID 继续读取和配置，且不会关闭编辑器或再次创建副本

#### Scenario: 创建后读取失败
- **WHEN** 创建已成功但读取新资源失败
- **THEN** 页面保留已创建 ID 并允许重试读取同一资源

#### Scenario: 保存完整设置
- **WHEN** 管理员修改可编辑设置并保存
- **THEN** 系统在原生 settings 快照上合并未知扩展配置与分块配置，一次 PATCH 提交；不可变绑定不包含在更新请求中

#### Scenario: 作用域变化
- **WHEN** 账号、企业、目标或权限变化，或编辑器卸载
- **THEN** 旧异步链不得继续向原请求之外的作用域发起后续读取或写入，也不得覆盖新编辑状态

#### Scenario: 可见范围兼容
- **WHEN** 编辑现有知识库或新建知识库
- **THEN** 编辑器保留已有 private、tenant 或 scoped 范围；新建仅提供当前支持的 private/tenant 选项，不创建缺少受众配置的 scoped 资源

#### Scenario: 配置部门和成员受众
- **WHEN** 企业知识库管理员打开读取范围并具有组织或成员目录权限
- **THEN** 页面从当前企业的真实目录选择部门/成员，确认后整体替换受众；无权或查询失败的类别保持原分配并禁止编辑该类别

#### Scenario: 受众收窄影响已分配智能体
- **WHEN** 新受众会让已分配智能体的使用者失去读取权
- **THEN** 服务端拒绝变更，页面保留当前目录与可重试状态，不显示保存成功

### Requirement: Microsoft GraphRAG 通用参数展示

知识库编辑器的 Microsoft GraphRAG 设置 SHALL 保留模式、抽取模型、实体/关系类型、指令和构建缓存等知识库差异项。
产物语言、构建并发、抽取批次大小、单次输出上限和 GraphRAG 思考强度 SHALL 由部署配置 `[knowledge]` 管理，
编辑器 SHALL NOT 在表单中展示或保存这些通用参数。

#### Scenario: 查看 GraphRAG 设置

- **WHEN** 用户选择 Microsoft GraphRAG 模式
- **THEN** 抽取设置展示抽取模型和构建缓存，并提示通用参数由部署配置管理

#### Scenario: 保存 GraphRAG 设置

- **WHEN** 用户保存知识库
- **THEN** 提交的 `graph` 不包含产物语言、构建并发、抽取批次大小、单次输出上限或 GraphRAG 思考强度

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
RAG SHALL 作为向量与关键词混合检索的单一开关，默认开启；Wiki 与图谱默认关闭，普通索引模式下三种能力 SHALL 可组合，独立的[微软 GraphRAG](../microsoft-graphrag/spec.md) 模式除外。
至少保留一种索引策略；只有开启向量索引时才要求 Embedding 模型。

#### Scenario: 默认配置
- **WHEN** 管理员新建知识库
- **THEN** RAG 开启，Wiki 与图谱关闭，并说明三者可组合而非互斥

#### Scenario: 仅开启 Wiki 或图谱
- **WHEN** 管理员关闭 RAG 但开启 Wiki 或图谱
- **THEN** 前端允许提交，后端按对应能力校验合成模型或图谱配置

### Requirement: 图谱构建方式与图存储分离
普通索引模式的图谱设置 SHALL 分别展示构建方式与图存储。构建方式 SHALL 提供实体关系图谱、LightRAG 与 GraphRAG；
图存储 SHALL 提供内置图存储或已登记的 Neo4j。界面 SHALL 明确 Neo4j 是图数据库而非构建算法。

#### Scenario: 选择 LightRAG 与 Neo4j
- **WHEN** 管理员需要外部图数据库和轻量抽取
- **THEN** 可以同时选择 LightRAG 构建方式与 Neo4j 图存储，而不是在两者之间二选一

#### Scenario: 选择 GraphRAG
- **WHEN** 管理员需要跨文档全局总结
- **THEN** 选择 GraphRAG，并看到其包含社区发现与社区报告、构建成本更高的说明

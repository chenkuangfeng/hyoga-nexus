# 设计

## 页签模型

知识库内容页继续保留“文档”和“图片库”，中间入口按索引策略生成：

| 索引策略 | 中间页签 |
| --- | --- |
| 仅 Wiki | Wiki、图谱 |
| 仅图谱 / GraphRAG | 实体、图谱 |
| Wiki 与图谱同时启用 | Wiki、实体、图谱（Wiki 内部保留页面关系图视图） |

页签 key 使用：

- `wiki`：Wiki 页面浏览。
- `entities`：现有 `KnowledgeGraphBrowser`，包含实体、关系、分段、社区和构建状态五个子页签。
- `graph`：关系画布。启用图谱时使用 GraphRAG 画布；仅有 Wiki 时使用 Wiki 页面关系图。

旧链接 `tab=entity-graph` 映射到 `entities`。Wiki-only 的 `tab=graph` 仍表示 Wiki 页面关系图。

## 图谱画布

新增 `KnowledgeGraphView.vue`，复用 `fetchGraphStatus()`、`fetchGraphOverview()` 和 `KnowledgeGraphCanvas`。画布页只展示：

- 当前 ready 快照的实体、关系摘要。
- 关系画布与实体详情抽屉。
- 构建中每 5 秒刷新；ready 构建变化时重新读取概览。

画布页不再展示“新上传文档尚未进入图谱”等顶部提醒，也不在画布上方显示截断提示。构建失败和产物缺失仍由“实体”页的
构建状态提供诊断，不在浏览画布顶部重复提示。

## 提醒处理

`KnowledgeGraphBrowser` 移除 `lagMessage` 计算与顶部快照延迟提醒，并移除关系画布上方的截断提示。实际错误提示与
Microsoft GraphRAG 阶段限制说明保留在构建状态区域。

## 兼容与边界

- `KnowledgeBase.vue` 根据 `indexing_strategy.wiki_enabled`、`indexing_strategy.graph_enabled` 和
  `graph.mode === 'microsoft_graphrag'` 组织页签；不修改后端契约。
- Wiki-only 时 `WikiBrowser` 直接以 `view='graph'` 渲染页面关系图。
- Wiki 与图谱同时启用时，`wiki_view=graph` 继续在 Wiki 内部打开页面关系图，避免丢失现有能力。

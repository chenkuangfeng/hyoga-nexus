# 设计

## 配置契约

`knowledge_bases.settings.graph` 新增可选字段：

```json
{
  "mode": "microsoft_graphrag",
  "language": "Chinese"
}
```

- `language` 只对 `microsoft_graphrag` 生效，允许 `Chinese`、`English`。
- 缺省值由后端统一解析为 `Chinese`，避免既有配置和前端旧版本继续生成英文产物。
- `GraphConfig` 增加 `language` 字段；图状态接口在微软模式下返回该值。
- 不新增数据库列或迁移；字段随现有 settings JSON 保存。

## 提示词注入

GraphRAG 3.3 的 `GraphRagConfig` 没有顶层 `language` 选项，但支持为以下阶段指定提示词文件：

- `extract_graph.prompt`
- `summarize_descriptions.prompt`
- `community_reports.graph_prompt`
- `community_reports.text_prompt`

构建前读取 GraphRAG 内置提示词，附加目标语言约束并写入当前快照的 `prompts/` 目录，再把绝对路径写入
`GraphRagConfig`。中文模式还会替换抽取提示词中的 `Return output in English`，避免原生英文指令与目标语言冲突。

语言约束覆盖：

- 实体描述和关系描述。
- 实体/关系描述摘要。
- 社区报告的标题、摘要、评级说明和发现项。

实体名称保留来源文本中的写法，`[Data: ...]` 等结构化引用格式保持英文不变。提示词内容参与 GraphRAG 缓存键，
因此切换语言不会错误复用另一语言的模型结果。

## 界面

Microsoft GraphRAG 的“抽取设置”增加“产物语言”下拉框，默认简体中文，可切换 English。
切换语言与修改实体类型、缓存一样通过现有 settings PATCH 保存，并由既有图谱变更检测触发重建。

## 兼容与边界

- 非微软图谱模式忽略 `language`，继续使用 Nexus 自己的抽取和报告提示词。
- 既有图谱配置没有 `language` 时解析为 `Chinese`；重建后使用中文，但不会自动触发重建。
- 语言只决定生成文本，不改变原始实体名、关系结构、检索授权或来源映射。

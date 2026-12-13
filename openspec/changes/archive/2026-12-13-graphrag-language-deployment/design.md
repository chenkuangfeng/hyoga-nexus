# 设计

`[knowledge].graph_language` 是部署级配置，允许 `Chinese` 或 `English`，缺省 `Chinese`。`GraphConfig` 从
`knowledge_settings()` 读取该值并传给 GraphRAG 构建；批次缓存指纹已经包含 `language`，因此切换语言后相关批次
自然失效并重新抽取。图谱状态接口返回部署配置的生效值。知识库表单移除产物语言下拉，仅显示部署配置说明。

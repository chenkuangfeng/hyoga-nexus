# GraphRAG 批次抽取与内容缓存

Microsoft GraphRAG 当前一次把整库分段交给原生 `build_index()`。构建失败后只能依赖 GraphRAG 自己的缓存目录，
无法按批次确认完成范围，也无法在重复构建时直接跳过未变化的内容。文档重新上传会生成新的版本和分段 ID，
如果按数据库 ID 缓存，即使文档内容完全不变也会全部重算。

本次把 Microsoft GraphRAG 的实体/关系抽取拆成可恢复的内容批次：

- 按文档版本分组、按分段 ordinal 排序，每批包含可配置数量的原始分段；
- 批次是原子单位，全部成功才写缓存，任意失败则整批丢弃；
- 批次缓存键只使用分段内容哈希和抽取配置指纹，不使用 `version_id`、`chunk_id` 或 `build_id`；
- 构建重试跳过已完成批次，文档内容不变时复用已有批次结果；
- 摘要、社区、报告和向量仍作为全局阶段，在所有批次完成后执行。

## 范围

- 新增 `knowledge_graph_build_batches` 与 `knowledge_graph_batch_cache` 两张表。
- 为 `knowledge_chunks` 增加持久化 `content_hash`。
- Microsoft GraphRAG 从 Nexus 分段直接生成 text units，并按批次抽取实体和关系。
- 批次结果写入外部压缩文件，数据库只保存索引和校验信息。
- 构建进度展示批次完成数、缓存命中数和模型调用数。

## 非目标

- 不把实体摘要、社区报告或向量生成拆成逐批任务。
- 不新增 item 明细表或 text unit 映射表。
- 不改变非 Microsoft 图模式的现有逐分段缓存。
- 不把批次作为独立 `background_jobs`；一个 GraphRAG build 仍对应一条后台任务。

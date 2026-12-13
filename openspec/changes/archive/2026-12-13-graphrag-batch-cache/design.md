# 设计

## 表结构

`knowledge_chunks.content_hash` 保存实际分段文本的 SHA-256。写入、编辑或重建父分段时同步更新；历史空值在
构建规划时按当前文本回退计算。

`knowledge_graph_build_batches` 是 build 的执行检查点：

- `build_id + batch_no` 唯一；
- `batch_key` 是该批内容的缓存键；
- `chunk_ids` 保存本批实际分段，供恢复和来源映射；
- `state` 取 `pending`、`running`、`done`、`failed`；
- 失败批次在新一次 build 尝试中重新变为 `pending`，已完成批次保持 `done`。

`knowledge_graph_batch_cache` 跨 build 复用结果：

- 唯一键为 `(tenant_id, kb_id, batch_key)`；
- `result_ref` 指向 `data_dir/graphrag_batches` 下的压缩 JSON；
- `result_sha256` 和 `result_size` 校验文件；
- `last_used_at` 支持后续按 LRU 清理。

缓存文件只保存批内局部结果、`slot` 和 `content_hash`；命中时按内容哈希重新挂到当前 chunk id，不保存 build、version 或数据库实体 ID。

## 批次规划

1. 按当前文档版本分组，版本内按 `ordinal` 排序。
2. 每 `batch_size` 个分段切一批，默认 100，允许 1～1000。
3. 批次 `batch_key` 由排序后的分段内容哈希、抽取模型、实体/关系类型、指令、语言、提示词版本和
   GraphRAG 版本组成。
4. 新 build 创建批次行；同一 build 重试时保留 key 相同的完成批次，内容变化则重建批次计划。

## 抽取与恢复

Microsoft 构建不再让 GraphRAG 重新切分文档。Nexus 分段直接写成 `text_units`，其 id 为 chunk id，
`document_id` 为文档版本 id；这样实体和关系的 `text_unit_ids` 可以稳定映射回当前分段。

自定义 GraphRAG workflow `extract_graph_batched` 按批次处理：

1. 查询 `batch_key`，命中则读取缓存文件并校验 SHA-256。
2. 未命中则对批内每个 text unit 单独调用 GraphRAG `GraphExtractor`；保留其 gleanings 行为。
3. 任意 text unit 抛错则整批失败，不写缓存、不标记完成。
4. 全部成功后先原子写入结果文件，再写缓存行并标记 `done`。
5. 所有批次完成后合并实体/关系，执行全局摘要、社区、报告和向量阶段。

进程在“文件写完、数据库未提交”之间退出时，只会留下孤儿文件；下次按 miss 重算。缓存行存在但文件缺失或
校验失败时删除该行并按 miss 处理。

## 兼容性

- 非 Microsoft 模式继续使用原有 `knowledge_graph_extractions`。
- `knowledge_graph_builds`、图存储和查询接口不变；只增加批次进度字段到现有 `progress` JSON。
- 批次抽取结果仍进入 GraphRAG 原生输出表，查询、授权和快照可见性语义不变。

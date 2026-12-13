# 设计

## 部署配置

`[knowledge]` 新增以下通用参数，worker 启动时读取，修改后需重启 worker：

- `graph_concurrent_requests`：单个 GraphRAG 构建内部模型调用并发，`1-32`，默认 `1`。
- `graph_batch_size`：每个抽取批次包含的原始分段数，`1-1000`，默认 `100`。
- `graph_max_tokens`：单次实体/关系抽取调用的输出上限，`256-65536`，默认 `8192`。
- `graph_reasoning_effort`：GraphRAG 专属思考强度，默认 `auto`。`auto` 跟随模型 Profile；`off` 不发送该字段；
  `none`、`minimal`、`low`、`medium`、`high`、`xhigh`、`max` 覆盖模型 Profile 的值。

知识库 `settings['graph']` 中旧的 `concurrent_requests`、`batch_size`、`max_tokens` 不再读取；表单也不再提交这些字段。
旧数据保留但不参与构建，避免升级时因历史值不同产生隐式行为。

## 调用链

`GraphConfig` 从 `knowledge_settings()` 取得通用参数。构建回调把 `max_tokens` 和 `graph_reasoning_effort` 传给
`llm.complete`；worker 在解析模型 Profile 后按 GraphRAG 配置合并选项，再创建模型客户端。合并规则与智能体 generation
覆盖一致：`auto` 不变，`off` 删除键，其他值覆盖。

批次缓存指纹加入 `reasoning_effort`，避免切换思考强度后复用旧抽取结果。并发和批次大小不进入指纹，因为它们不改变同一批
内容对应的模型输出语义。

## 界面

知识库 GraphRAG 设置保留模式、缓存、产物语言、抽取模型、实体/关系类型、指令等差异项；移除并发、批次大小、
单次输出上限输入，显示一行只读说明，指向 `configs/nexus.toml` 的 `[knowledge]`。

# 设计

## 配置分层

部署级参数放在 `[knowledge]`，与 GraphRAG 的 `graph_*` 保持一致：

- `wiki_max_tokens`：默认 `4000`，范围 `256`～`65536`。
- `wiki_reasoning_effort`：默认 `auto`，支持 `auto`、`off`、`none`、`minimal`、`low`、`medium`、`high`、
  `xhigh`、`max`。
- `wiki_retry_on_output_exhaustion`：默认 `true`。
- `wiki_retry_reasoning_effort`：默认 `minimal`，只允许 `none` 或 `minimal`。

知识库级 `settings.wiki_config` 继续保存 `synthesis_model_id`、`extraction_granularity`、
`max_pages_per_ingest`、`content_instructions`、`extraction_instructions` 和 `language`。这些值决定该库合成什么内容，
而不是整个 worker 如何调用模型。

## 调用接入

`wiki_ingest._ask` 是所有 Wiki 模型调用的唯一入口，读取一次部署配置后：

1. 将调用方传入的预算与 `wiki_max_tokens` 取较小值，避免去重、目录和首页等辅助提示被无意放大。
2. 将 `wiki_reasoning_effort` 传给模型适配器；`auto` 保持模型 Profile，`off` 不发送思考强度字段。
3. 仅当首次调用返回 `model_output_exhausted` 且 `wiki_retry_on_output_exhaustion=true` 时，使用
   `wiki_retry_reasoning_effort` 重试一次。
4. 重试仍耗尽、或已关闭重试时抛出 `WikiFailed`，由任务编排标记为永久失败，不再按相同参数退避重试。

其他 `RuntimeFault`（限流、超时、普通空响应）保持原样，继续使用任务级退避。

## 兼容性

默认值保持现有行为：4000 Token、`auto` 思考强度、耗尽后以 `minimal` 重试一次。未配置新键时无需迁移，已有 Wiki
知识库重新执行任务即可使用新的部署控制。配置在 worker 处理任务时读取，修改后需重启 worker 才会稳定应用。

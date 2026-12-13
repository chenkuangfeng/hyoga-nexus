# 设计

## 配置

`[knowledge]` 新增两个整数配置：

- `graph_build_timeout_seconds`：`0-86400`，缺省 `7200`。`0` 关闭整体构建超时，其余值限制一次
  Microsoft GraphRAG 构建从开始到 `microsoft.build()` 返回的总时长。
- `graph_model_timeout_seconds`：`1-3600`，缺省 `300`。用于 GraphRAG 对话模型和 Embedding 客户端的单次请求超时。

配置在 worker 启动或每次构建读取；修改后需重启 worker。非法值由 `knowledge_settings()` 拒绝，避免拼写错误静默生效。

## 构建接线

`packages/platform/.../graph/build.py` 的 `_build_microsoft()` 不再使用 `asyncio.timeout(25 * 60)`，而是读取
`graph_build_timeout_seconds`。值为 `0` 时直接等待构建完成；非零时使用 `asyncio.timeout`。超时后抛出
`GraphBuildTimeout`，消息包含实际上限和调整方式，避免界面只显示空的 `TimeoutError`。

整体超时仍走现有 `run_build()` 异常处理：记录错误、推进进度事件，并按 `BACKOFF` 重新调度，直到成功或达到既有
最大尝试次数。任务心跳、取消、worker 停止和快照清理逻辑不变。

## 模型请求

`apps/worker/.../knowledge_index.py` 的 `knowledge_completer()` 把 `graph_model_timeout_seconds` 传给
`create_model()`；`_build_embedder()` 在 `purpose='knowledge.graphrag'` 时把同一值传给 `create_embedder()`。
交互式 Run 和普通知识库索引的超时保持不变。

## 兼容

旧配置没有两个新键时使用更宽松的缺省值，不再受 25 分钟硬上限影响。此前已失败的构建需要重新构建；配置变更不自动
触发重建。

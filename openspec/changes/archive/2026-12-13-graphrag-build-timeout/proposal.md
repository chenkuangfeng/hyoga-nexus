# GraphRAG 构建超时可配置

Microsoft GraphRAG 构建在实体抽取阶段会报 `TimeoutError`。代码中整个 GraphRAG 构建被硬编码为 25 分钟
总超时，大型语料或单并发抽取很容易超过该上限；同时 GraphRAG 单次对话请求沿用 60 秒、Embedding 请求沿用
30 秒的通用超时，长实体抽取可能被提前截断。

本次变更把整体构建和单次模型请求的超时都变成正式部署配置：

- `[knowledge].graph_build_timeout_seconds` 控制一次完整 GraphRAG 构建，缺省 `7200` 秒，`0` 表示不设整体超时。
- `[knowledge].graph_model_timeout_seconds` 控制构建中的单次对话和 Embedding 请求，缺省 `300` 秒。
- 整体超时不再只显示空的 `TimeoutError`，而是记录包含配置项和上限的明确原因，并按既有后台任务退避重试。

## 非目标

- 不新增知识库级超时覆盖和前端输入；需要不同规模时先通过部署配置调整。
- 不改变 GraphRAG 任务租约、心跳、取消和重试次数。
- 不提高交互式 Run 的模型超时。

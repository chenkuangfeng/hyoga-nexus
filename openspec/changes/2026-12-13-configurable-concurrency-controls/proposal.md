# 可配置的模型与 GraphRAG 并发控制

模型路由已经支持 `max_concurrency` 和 GraphRAG 已经使用 `concurrent_requests`，但前者只能通过手工写入模型
Profile 的 `options` 才能生效，且模型保存 API 会拒绝该字段；后者由代码固定为 `1`。管理员无法根据供应商的并发
额度调整构建速度或在多 worker 部署中控制突发流量。

本次变更把两项都变成正式配置：模型 Profile 可保存 `max_concurrency`，GraphRAG 知识库可保存
`graph.concurrent_requests`。配置文件提供部署级默认值，分别由 `[model].max_concurrency` 和
`[knowledge].graph_concurrent_requests` 控制。示例配置文件的注释同步改为中文，便于本地部署阅读。

## 范围

- 模型 Profile `options.max_concurrency` 的后端校验、保存与模型编辑界面。
- `[model].max_concurrency` 部署默认值和 worker 进程级冷却注册表接线。
- GraphRAG `graph.concurrent_requests` 的知识库校验、构建接线、状态接口与编辑界面。
- `[knowledge].graph_concurrent_requests` 部署默认值。
- 相关规格、模块文档、示例配置注释和回归测试。

## 非目标

- 不实现跨 worker 进程共享的并发计数；每个 worker 仍独立计数。
- 不增加 RPM/TPM 令牌桶或主动限流；继续使用现有冷却与 AIMD。
- 不增加模型级最小请求间隔的界面配置。
- 不新增知识库级备用模型配置。

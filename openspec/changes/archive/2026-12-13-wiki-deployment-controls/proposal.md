# Wiki 部署级模型输出控制

## 背景

Wiki 合成当前把单次输出上限固定为 4000 Token，并在 `model_output_exhausted` 后固定使用
`reasoning_effort=minimal` 重试一次。推理模型、供应商输出上限和部署负载不同，运维无法只调整 Wiki 的模型调用策略，
也不需要为每个知识库重复保存这些部署级参数。

Microsoft GraphRAG 已把产物语言、输出上限和思考强度统一放在 `configs/nexus.toml` 的 `[knowledge] graph_*`，
知识库表单只保留与具体知识库有关的模型和业务配置。Wiki 采用相同的配置分层。

## 范围

- 在 `[knowledge]` 增加 `wiki_max_tokens`、`wiki_reasoning_effort`、
  `wiki_retry_on_output_exhaustion` 和 `wiki_retry_reasoning_effort`。
- Wiki 的抽取、摘要、页面、去重、目录和首页调用统一读取这些部署级设置。
- `wiki_max_tokens` 作为 Wiki 单次调用输出预算的上限；原本预算更小的辅助调用继续使用较小值。
- 输出预算耗尽重试可按配置关闭；开启时使用配置的 `none` 或 `minimal` 思考强度重试一次，重试仍失败则永久失败。
- 补充配置校验、Wiki 调用回归测试、部署示例与知识库模块文档。

## 非目标

- 不自动切换 Wiki 合成模型，不修改模型 Profile，也不改变普通对话或智能体请求。
- 不新增知识库级输出上限、思考强度或重试字段，不改变现有 `wiki_config` 的业务配置结构。
- 不调整文档截断长度、提示词内部参数、后台 `wiki` lane 并发或任务级限流退避策略。

# GraphRAG 通用参数收口到部署配置

## 背景

`reasoning_effort` 属于模型 Profile，关闭后会影响普通对话、智能体和记忆抽取。GraphRAG 的并发、批次大小和单次输出上限
属于部署级通用参数，继续放在每个知识库表单里会造成重复配置和知识库之间的不一致。

## 范围

- 在 `[knowledge]` 增加 `graph_batch_size`、`graph_max_tokens`、`graph_reasoning_effort`，并继续复用
  `graph_concurrent_requests`。
- GraphRAG 构建统一读取这些部署配置；知识库表单不再提供并发、批次大小、单次输出上限和思考强度输入。
- `graph_reasoning_effort` 只覆盖 GraphRAG 后台模型调用，不修改模型 Profile，因此普通对话和智能体不受影响。
- 图谱状态接口返回部署配置的生效值，供界面展示和排障。
- 将 `reasoning_effort` 纳入批次缓存指纹。

## 非目标

- 不改变知识库的模式、图存储、抽取模型、实体/关系类型、指令、产物语言和缓存类型等差异项。
- 不改变模型 Profile 的思考强度设置及其企业端编辑入口。

# GraphRAG 输出控制与推理强度

## 背景

推理模型在 GraphRAG 实体抽取时可能把全部输出预算用于思考，`finish_reason=length` 且可见正文为 0，平台只能以
`model_output_exhausted` 终止构建。当前模型编辑界面没有推理强度选项，GraphRAG 抽取输出上限也固定为 8192。

## 范围

- 在模型设置中增加 `reasoning_effort` 选择，支持跟随供应商默认、`none`、`minimal`、`low`、`medium`、
  `high`、`xhigh`、`max`。
- 在知识库 Microsoft GraphRAG 配置中增加 `graph.max_tokens`，默认 8192，范围 256～65536。
- GraphRAG 抽取调用使用该知识库配置，并将 `max_tokens` 纳入抽取缓存指纹。
- 图谱状态接口与知识库设置界面读写该配置。

## 非目标

- 不改变模型供应商协议；`reasoning_effort` 仍按现有 OpenAI 兼容字段发送。
- 不自动为知识库选择模型或自动改写已有模型 Profile。
- 不改变摘要、社区报告和向量阶段失败后的重试策略。

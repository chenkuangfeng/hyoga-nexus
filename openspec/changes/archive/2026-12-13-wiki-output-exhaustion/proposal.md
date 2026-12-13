# Wiki 合成输出预算耗尽恢复

## 背景

Wiki 合成沿用后台知识模型调用。推理模型生成摘要、实体或概念页时，可能把单次 4000 输出 Token 全部用于思考，
最终返回 `finish_reason=length`、可见正文为空。后台调用将其分类为 `RuntimeFault: model_output_exhausted`，
但 Wiki 任务当前会把该确定性错误当作普通瞬时失败，按相同模型和参数退避重试，既无法成功，又重复消耗模型调用。

## 范围

- Wiki 合成调用遇到 `model_output_exhausted` 时，使用 `reasoning_effort=minimal` 重试一次。
- 重试仍耗尽输出预算时，将 Wiki 任务标记为永久失败，并提示选择非推理合成模型或降低思考强度。
- 保留其他模型错误现有的重试与退避行为。

## 非目标

- 不自动切换 Wiki 合成模型，也不修改模型 Profile。
- 不改变普通对话、智能体、GraphRAG 或摘要请求的输出预算。
- 不新增数据库列、接口字段或前端配置项。

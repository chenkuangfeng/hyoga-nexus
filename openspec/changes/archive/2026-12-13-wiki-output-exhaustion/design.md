# 设计

## 调用层重试

`wiki_ingest._ask` 是 Wiki 所有模型调用的唯一入口。首次调用保持模型 Profile 的思考强度，避免降低正常生成质量。
仅当调用抛出 `RuntimeFault('model_output_exhausted')` 时，使用 `reasoning_effort=minimal` 重试同一请求一次。

重试复用相同模型、提示和输出上限，只降低推理占用，不自动提高 `max_tokens`。这样不会因供应商不支持更高输出上限而
引入新的请求失败，也符合“先降低思考强度，再调整输出预算”的既有运维建议。

## 永久失败

重试仍返回 `model_output_exhausted` 时，`_ask` 抛出 `WikiFailed`。知识任务编排已经把 `WikiFailed` 映射为
`failed`，因此不会继续按相同参数退避重试。错误文案提示选择非推理合成模型，或把思考强度设为 `minimal`/`none`。

其他 `RuntimeFault`（例如限流、超时或空响应）继续原样抛出，保留既有任务级退避与重试策略。

## 兼容性

不新增配置或持久化字段。已有 Wiki 知识库无需迁移；失败任务重新执行后即可采用新的重试行为。

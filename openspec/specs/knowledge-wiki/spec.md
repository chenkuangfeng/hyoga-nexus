# Wiki 合成

来源：`openspec/changes/archive/2026-12-13-wiki-output-exhaustion`。

## 需求

### 需求：Wiki 合成输出预算耗尽恢复

Wiki 合成调用在模型把输出预算用于推理内容、未生成可见正文时，系统 SHALL 使用更低思考强度重试一次；重试仍失败时
SHALL 将任务标记为永久失败并保留可操作原因，不得按相同模型和参数继续退避重试。

#### 场景：推理耗尽后降低思考强度

- **WHEN** Wiki 模型调用返回 `model_output_exhausted`
- **THEN** 系统使用 `reasoning_effort=minimal` 重试同一调用一次

#### 场景：重试仍然耗尽输出预算

- **WHEN** 降低思考强度后的重试仍返回 `model_output_exhausted`
- **THEN** Wiki 任务永久失败
- **AND** 错误提示选择非推理合成模型或将思考强度设为 `minimal`/`none`

#### 场景：其他模型错误保持原有策略

- **WHEN** Wiki 模型调用返回限流、超时或其他非输出耗尽错误
- **THEN** 系统不执行思考强度降级重试，继续使用现有任务级退避策略

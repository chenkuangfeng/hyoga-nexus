# Wiki 合成

来源：`openspec/changes/archive/2026-12-13-wiki-output-exhaustion`、
`openspec/changes/archive/2026-12-13-wiki-deployment-controls`。

## 需求

### 需求：Wiki 合成输出预算耗尽恢复

Wiki 合成调用在模型把输出预算用于推理内容、未生成可见正文时，系统 SHALL 根据
`[knowledge].wiki_retry_on_output_exhaustion` 决定是否重试。开启时 SHALL 使用
`[knowledge].wiki_retry_reasoning_effort` 重试一次，默认 `minimal`；关闭时 SHALL 直接永久失败。重试仍失败时
SHALL 将任务标记为永久失败并保留可操作原因，不得按相同模型和参数继续退避重试。

#### 场景：推理耗尽后降低思考强度

- **WHEN** Wiki 模型调用返回 `model_output_exhausted` 且 `wiki_retry_on_output_exhaustion=true`
- **THEN** 系统使用 `wiki_retry_reasoning_effort` 重试同一调用一次
- **AND** 默认使用 `reasoning_effort=minimal`

#### 场景：重试仍然耗尽输出预算

- **WHEN** 降低思考强度后的重试仍返回 `model_output_exhausted`
- **THEN** Wiki 任务永久失败
- **AND** 错误提示提高 `wiki_max_tokens`、降低思考强度或选择非推理合成模型

#### 场景：关闭自动重试

- **WHEN** Wiki 模型调用返回 `model_output_exhausted` 且 `wiki_retry_on_output_exhaustion=false`
- **THEN** 系统不发起第二次调用并直接将 Wiki 任务标记为永久失败

#### 场景：其他模型错误保持原有策略

- **WHEN** Wiki 模型调用返回限流、超时或其他非输出耗尽错误
- **THEN** 系统不执行思考强度降级重试，继续使用现有任务级退避策略

### 需求：Wiki 部署级模型输出控制

Wiki 合成 SHALL 从部署配置 `[knowledge]` 读取模型调用控制：`wiki_max_tokens` 默认 `4000`、范围
`256`～`65536`；`wiki_reasoning_effort` 默认 `auto`；`wiki_retry_on_output_exhaustion` 默认 `true`；
`wiki_retry_reasoning_effort` 默认 `minimal`，只允许 `none` 或 `minimal`。非法配置 SHALL 在读取部署配置时
以明确错误拒绝。

每次 Wiki 模型调用的输出预算 SHALL 不超过 `wiki_max_tokens`；辅助调用保留自身更小的预算。首次调用 SHALL 使用
`wiki_reasoning_effort`，耗尽重试 SHALL 使用 `wiki_retry_reasoning_effort`。

#### 场景：提高 Wiki 输出预算

- **WHEN** 运维将 `wiki_max_tokens` 从 `4000` 提高到 `8192`
- **THEN** Wiki 的抽取、摘要和页面调用使用 `8192`；去重、目录和首页调用继续使用各自较小预算

#### 场景：降低 Wiki 输出预算

- **WHEN** 运维将 `wiki_max_tokens` 设为 `2048`
- **THEN** 所有预算高于 `2048` 的 Wiki 调用使用 `2048`

#### 场景：指定 Wiki 思考强度

- **WHEN** 运维将 `wiki_reasoning_effort` 设为 `none` 或 `minimal`
- **THEN** 该覆盖只作用于 Wiki 后台模型调用，不改变普通对话和智能体使用的模型 Profile

#### 场景：非法部署配置

- **WHEN** `wiki_max_tokens` 越界、思考强度不受支持，或重试思考强度不是 `none`/`minimal`
- **THEN** 读取部署配置失败并指出对应的 `[knowledge]` 键，不使用静默回退值

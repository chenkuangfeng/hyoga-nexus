## ADDED Requirements

### Requirement: GraphRAG 后台模型调用限流恢复

Microsoft GraphRAG 索引 SHALL 对抽取、社区报告等后台对话模型调用使用与 Native Run 一致的限流重试策略。
在尚未产生输出时遇到 `model_rate_limited`、`model_provider_unavailable` 或 `model_timeout`，后台调用 SHALL
按策略退避并重试；重试耗尽后才将构建标记为失败并保留稳定原因。

#### Scenario: 抽取调用遇到临时限流

- **WHEN** GraphRAG 构建调用模型时收到 429 或 `model_rate_limited`
- **THEN** 后台调用在策略允许的范围内等待并重试，构建不因单次限流立即失败。

#### Scenario: 重试耗尽

- **WHEN** 模型持续限流超过重试策略
- **THEN** 构建状态保留 `model_rate_limited`，按既有任务退避策略再次调度，并最终显示可读失败原因。

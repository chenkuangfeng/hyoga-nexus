# Run 上下文预算

## Requirements

### Requirement: 模型上下文窗口

Native SHALL 按模型配置的 K Token 窗口规划输入与输出，缺省采用 200K。智能体预算只覆盖[空间配置允许的五项](../space-runtime-settings/spec.md)，不覆盖模型窗口。

#### Scenario: 模型设置 128K 窗口
- **WHEN** 模型配置为 128K，历史智能体配置含旧窗口字段
- **THEN** 执行按 128000 Token 规划，忽略旧字段

### Requirement: Cumulative Run token use is optional
The system SHALL allow a Run to continue beyond 16000 cumulative tokens when no explicit cumulative token cap is configured, while preserving configured positive hard caps and per-request/context/runtime limits.

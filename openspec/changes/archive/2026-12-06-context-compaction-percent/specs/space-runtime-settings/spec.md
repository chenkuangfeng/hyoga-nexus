## ADDED Requirements

### Requirement: 上下文压缩触发比例

系统 SHALL 允许空间管理员配置 1–100 的整数百分比，默认 80。智能体 SHALL 可单独覆盖或继承。新 Run SHALL 冻结实际比例，旧快照缺省 SHALL 使用 80。Native SHALL 按预留输出后的计划输入窗口乘以该比例判断压缩，并继续执行请求预算限制。

#### Scenario: 智能体覆盖空间比例

- WHEN 空间配置 80%，智能体配置 70%，窗口为 128000 且最大生成上限为 20000
- THEN 新 Run 的比例阈值为 75600 个估算输入 Token，清除覆盖后提交的新 Run 使用 86400。

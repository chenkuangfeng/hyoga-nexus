# Native 模型请求与错误映射

真实 SenseNova 验收见[路线图第 7.1 节](../../../docs/roadmap.md)。

## Requirements

### Requirement: 内容安全拒绝使用独立错误码
Native 模型适配器 MUST 将供应商的内容安全拒绝映射为 `model_content_rejected`，且不重试。

#### Scenario: 供应商安全审查拒绝
- **WHEN** 模型供应商返回安全拒绝（例如 SenseNova `code=18` 与 `Inappropriate input/output rejected for security reasons`）
- **THEN** Run 以 `model_content_rejected` 失败，界面提示内容安全策略拒绝并建议开始新会话或移除相关内容；供应商原文不进入对外错误详情

#### Scenario: 普通参数拒绝不受影响
- **WHEN** 供应商返回其他 `invalid_request_error`
- **THEN** 仍映射为 `model_request_rejected`

### Requirement: 发送边界清洗不可见格式字符
Native 模型适配器 MUST 在发送前移除消息内容和助手工具调用参数中的 Unicode `Cf` 字符，并保留 ZWNJ/ZWJ。

#### Scenario: 工具输出含零宽空格
- **WHEN** 工具结果或历史消息包含 U+200B 等不可见格式控制字符
- **THEN** 供应商收到的 wire 请求不含这些字符，规范历史、消息表、工具输出和轨迹快照仍保存原文

#### Scenario: 保留有意义的连接符
- **WHEN** 文本包含 ZWJ/ZWNJ 组成的 emoji 或书写序列
- **THEN** 发送边界保留 U+200C/U+200D，不改变可见结果

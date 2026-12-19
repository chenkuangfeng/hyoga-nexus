# provider-content-rejection Specification

## Purpose

区分供应商内容安全拒绝与其他请求参数拒绝，向用户提供准确、可执行的错误说明。

## Requirements

### Requirement: 内容安全拒绝使用独立错误码
Native 模型适配器 MUST 将供应商的内容安全拒绝映射为 `model_content_rejected`，且不重试。

#### Scenario: 供应商安全审查拒绝
- **WHEN** 模型供应商返回安全拒绝（例如 SenseNova `code=18` 与 `Inappropriate input/output rejected for security reasons`）
- **THEN** Run 以 `model_content_rejected` 失败，界面提示内容安全策略拒绝并建议开始新会话或移除相关内容；供应商原文不进入对外错误详情

#### Scenario: 普通参数拒绝不受影响
- **WHEN** 供应商返回其他 `invalid_request_error`
- **THEN** 仍映射为 `model_request_rejected`

## 范围

把供应商的内容安全拒绝从通用 `model_request_rejected` 中区分出来，给出稳定错误码和可执行提示；不重试、不自动更换模型。

## 背景

SenseNova 对包含其安全策略不接受的输入返回：

```json
{"error": {"code": 18, "type": "invalid_request_error",
           "message": "Inappropriate input/output rejected for security reasons"}}
```

平台原先按 `invalid_request_error` 映射为 `model_request_rejected`，界面提示“检查模型名称、请求参数”，与真实原因不符。该拒绝是永久性的，同一历史每次重发都会被拒绝。

## 需求

- 识别该供应商安全拒绝，映射为稳定的 `model_content_rejected`。
- 中文/英文界面提示模型供应商的内容安全策略拒绝了请求，并建议开始新会话或移除相关内容后重试；连接测试提示同步。
- 错误详情仍不携带供应商原文；服务端日志保留有界诊断字段。
- 不自动重试、不自动切换模型，避免绕过供应商安全策略。

## 设计

1. `nexus_runtimes.native.models.errors.failure` 在通用 400 映射前检查供应商安全拒绝：消息包含 `rejected for security reasons`，或 `code == 18` 且消息包含 `inappropriate`，返回非重试的 `ModelFault('model_content_rejected')`。
2. 新增稳定错误码文案：核心 `failure_message`、工作台中英文 `runtimeFailureMessages.ts`、模型连接测试 `CONNECTION_FAILURE_MESSAGES`。提示建议开始新会话或移除相关内容后重试。
3. 对外 `error_details` 不新增供应商原文；适配器的服务端日志继续记录 `status/code/type/param/message`，便于运维区分安全拒绝与参数错误。
4. 不加入 `RETRYABLE`，不触发备用模型；供应商安全策略属于外部约束，平台不尝试绕过。

## 风险

- 不同供应商的安全拒绝格式不同；当前只识别 SenseNova 的 `code=18` 和通用安全拒绝措辞，其余仍落到 `model_request_rejected`。
- 已包含被拒内容的会话无法原地恢复，需要新会话或更换模型/内容。

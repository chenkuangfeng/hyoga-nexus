## 范围

在 Native 模型请求的发送边界清除不可见的 Unicode 格式控制字符（`Cf`），避免部分 OpenAI 兼容供应商以 `invalid_request_error` 拒绝整次请求；规范历史、工具输出原文、摘要和审计保持原样。

## 背景

`web_search` 等工具返回的网页正文可能包含零宽空格等不可见字符。它们会被注入扫描标记为 `invisible_unicode`，但仍原样进入模型请求。SenseNova 等 OpenAI 兼容供应商对此返回 400 `invalid_request_error`，平台映射为 `model_request_rejected`，导致整个 Run 失败且无法从通用错误文案判断原因。

## 需求

- 发送到供应商的系统、用户、助手和工具消息内容，以及助手工具调用参数，在 wire 层移除 `Cf` 字符。
- 保留 ZWNJ/ZWJ（emoji 组合和部分文字书写依赖），不修改规范历史、存储的工具输出、摘要和错误详情。
- OpenAI Chat Completions、Responses 和 Anthropic Messages 适配器一致处理；不改变授权、终止判定或请求参数。

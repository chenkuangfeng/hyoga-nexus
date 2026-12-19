## 设计

1. 在 `nexus_runtimes.native.models.text` 提供 `visible_text`：移除 Unicode 类别 `Cf` 的字符，保留 U+200C/U+200D。仅对非空字符串做一次扫描，避免每轮重复拼接。
2. `OpenAICompatibleModel` 在构造 `messages` 时清洗 content 和 `tool_calls[].function.arguments`；`StructuredModel` 的 Anthropic/Responses 消息转换同样清洗。摘要模型和连接测试复用同一适配器，因此无需单独分支。
3. 清洗只作用于发送给供应商的 wire 副本。`RunContext`、消息表、工具输出、摘要来源和轨迹请求快照仍保存原文，便于审计和后续排查。
4. 该处理不扩大或缩小授权，不改变工具名、调用标识、参数结构和终止判定；仅去除无可见语义的格式控制字符。
5. 供应商仍拒绝时，适配器在服务端日志记录有界的 `status/code/type/param/message`；对外错误详情仍只保留通用原因和计数，避免把供应商原文暴露给客户端。

## 风险

- 少数文本（如依赖零宽字符的排版或水印）在模型侧丢失格式，但不会影响可见内容。
- 保留 ZWJ/ZWNJ 后，若某供应商同时拒绝这两类字符，仍需按该供应商扩展排除集；当前证据只涉及 U+200B。

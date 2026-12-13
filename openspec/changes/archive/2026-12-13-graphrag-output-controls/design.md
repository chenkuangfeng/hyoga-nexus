# 设计

## 模型思考强度

`ModelEditorForm` 增加 `reasoning_effort`，编辑已有对话模型时从 `options.reasoning_effort` 读取，保存时非空值写入
模型 Profile 的 `options`；空值不写入，使用供应商默认。非对话模型不显示该字段，也不发送该选项。

## GraphRAG 输出上限

`GraphConfig` 增加 `max_tokens`，仅在 `microsoft_graphrag` 模式解析和校验：

- 缺省 `8192`；
- 必须是非布尔整数，范围 `256`～`65536`；
- 知识库状态接口返回该值，设置界面提供输入；
- `build._build_microsoft` 的 `complete` 回调使用该值，不再固定 8192；
- `batches.extraction_fingerprint` 纳入 `max_tokens`，修改上限后相关批次缓存失效并重新抽取。

推理强度属于模型 Profile，输出上限属于知识库 GraphRAG 配置，两者独立。推荐先关闭或降低推理强度，再按需提高输出上限。

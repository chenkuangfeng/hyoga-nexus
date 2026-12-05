# 设计

参考 Hermes context_compressor.py 的 _compute_summary_budget、_serialize_records_for_summary、_fallback_anchors 和 _build_static_fallback_summary；比较 WeKnora rawArchive 后选用结构化交接，避免单纯消息前缀丢失工具证据。摘要目标受历史规模、接受预算减保护量、存储字符容量及生成额度共同限制；提示词给出目标，线上的硬输出上限仍遵守 Nexus 执行预算，不照搬 Hermes 省略 max_tokens。

独立纯文本模块负责先脱敏、清理思考块、消息头尾裁剪、工具调用关联及预算内历史投影。保留旧摘要，整体过大时对新记录均匀分配预算并显式标记省略。生成过程使用独立存储字符上限，不再 limit//3；输出 Token 仍由请求预算控制。完整性与合并预算检查保持。

本地兜底包含旧摘要、原始用户请求、操作记录、工具结果、文件线索与错误线索；不把调用事实断言为完成。复用现有用户角色历史信封，只修改模型视图，不保存降级切点。模型生成结果再次脱敏；规则脱敏只覆盖常见明确凭据格式，不能保证识别任意秘密。

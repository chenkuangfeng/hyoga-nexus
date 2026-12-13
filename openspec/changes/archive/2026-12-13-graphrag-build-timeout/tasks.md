# 实施

- [x] 1. 增加 `[knowledge].graph_build_timeout_seconds` 与 `graph_model_timeout_seconds` 配置读取和校验
- [x] 2. 用可配置整体超时替换 GraphRAG 的 25 分钟硬编码，并返回明确超时原因
- [x] 3. 将 GraphRAG 对话与 Embedding 单次请求超时接入配置
- [x] 4. 更新示例配置、模块文档与规格
- [x] 5. 补充配置与超时回归测试
- [x] 6. 执行专项验证、提交并推送

# 实施

- [x] 1. 增加 `[model].max_concurrency` 与 `[knowledge].graph_concurrent_requests` 配置读取和校验
- [x] 2. 允许模型 Profile 保存 `max_concurrency` 并接入 worker 默认并发
- [x] 3. 增加 GraphRAG `graph.concurrent_requests` 解析、状态回填和构建接线
- [x] 4. 在模型编辑页增加并发上限输入，在 GraphRAG 设置页增加内部并发输入
- [x] 5. 将示例配置注释改为中文并补充新配置说明
- [x] 6. 补充后端与前端回归测试
- [x] 7. 同步规格与模块文档，执行专项验证、提交并推送

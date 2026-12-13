# 设计

## 模型 Profile 并发

`model_profiles.options` 新增可选整数 `max_concurrency`：

- `0` 或缺省：使用部署默认值 `[model].max_concurrency`；该值缺省为 `0`，表示没有静态上限。
- `1..1024`：限制同一 worker 进程内该 Profile 路由的同时在途请求数。
- 后端 `validate_model_options` 做类型与范围校验；模型设置页和工作台模型抽屉都提供输入框。
- worker 创建进程级 `CooldownRegistry` 时把部署默认值作为 `default_max_concurrency` 注入；Profile 上的非零值
  继续通过 `route_limit()` 覆盖默认值。现有 429 冷却和 AIMD 逻辑不变。

## GraphRAG 构建并发

知识库 `settings.graph.concurrent_requests` 新增可选整数：

- `0` 或缺省：使用 `[knowledge].graph_concurrent_requests`；该值缺省为 `1`。
- `1..32`：作为 Microsoft GraphRAG `GraphRagConfig.concurrent_requests`，控制单个构建内部抽取、摘要、社区报告、
  Embedding 等阶段的模型调用并发。
- `GraphConfig.parse()` 解析并校验后保存有效值；`microsoft.build()` 把它传给 `_config()`，不再硬编码。
- 状态接口返回知识库原始覆盖值，供编辑表单回填；GraphRAG 设置页只在 Microsoft GraphRAG 模式显示该字段。

## 配置与兼容

- `configs/nexus.example.toml` 增加 `[model]` 与 `[knowledge].graph_concurrent_requests` 的注释示例。
- 示例配置和 profile 示例中的英文注释翻译为中文；键名、值、段落结构保持不变。
- 旧模型和旧知识库没有新字段时行为保持原样：模型无静态上限，GraphRAG 内部并发为 `1`。
- 配置在 worker 启动时读取；修改 `[model]` 或 `[knowledge]` 默认值后需重启 worker。知识库覆盖值随设置保存即时生效，
  但已有构建需要重新构建才会使用新的内部并发。

# Nexus Runtimes

提供 Native 模型/工具执行循环、OpenAI-compatible / Anthropic 流式模型适配器、三态运行时能力矩阵（`capabilities/`）以及外部 Codex `app-server` 运行时适配器（`adapters/codex/`）。Native 实现按 `native/engine`、`native/context`、`native/models` 分工；Codex 适配器直连 `codex app-server --listen stdio://`（JSON-RPC 2.0），与应用入口注入的存储、会话绑定和在线审批桥协作。由 worker 装配运行，配置见 [worker](../../apps/worker/README.md)。

## 模块文档

- [功能需求](docs/requirements.md)
- [模块设计](docs/design.md)
- [总体架构](../../docs/architecture.md)

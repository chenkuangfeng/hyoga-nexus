# Nexus Runtimes

提供 Native 模型/工具执行循环、OpenAI-compatible / Anthropic 流式模型适配器、三态运行时能力矩阵（`capabilities/`）以及外部 Codex `app-server` 运行时适配器（`adapters/codex/`）。Native 实现按 `native/engine`、`native/context`、`native/models` 分工；Codex 适配器直连 `codex app-server --listen stdio://`（JSON-RPC 2.0），与应用入口注入的存储、会话绑定和在线审批桥协作。由 worker 装配运行，配置见 [worker](../../apps/worker/README.md)。

Native 的逐轮装配保留在 `native/context/assembler.py`，预算、历史选择、提供者与压缩共用 [nexus_context](../context/README.md)。

## Codex 协议验收

在仓库根目录运行 `uv run --locked pytest tests/test_codex_runtime.py` 检查模拟子进程。使用 `NEXUS_TEST_CODEX_BIN=codex uv run --locked pytest -qs tests/test_codex_cli.py` 检查实际安装版本，也可填写可执行文件绝对路径。测试在临时目录生成 Schema，使用环回地址上的合成 Responses 服务执行多次调用、长文本流和跨进程续聊，无需提供模型凭据。测试不会开放产品能力。

如需在线检查，在测试环境单独注入专用密钥 `NEXUS_TEST_CODEX_KEY`，同时设置 `NEXUS_TEST_CODEX_ONLINE=1` 和 `NEXUS_TEST_CODEX_BIN`，运行同一命令。在线用例会向默认供应商发送两轮固定提示，可能产生费用。请勿把密钥写入仓库。该用例只验证 CLI 通道，平台授权、审批与计量仍需端到端验收。

## 模块文档

- [功能需求](docs/requirements.md)
- [模块设计](docs/design.md)
- [总体架构](../../docs/architecture.md)

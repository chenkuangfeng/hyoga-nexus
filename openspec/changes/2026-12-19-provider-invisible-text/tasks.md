# 实施与验收清单

- [x] 在模型适配器发送边界清洗不可见格式控制字符，保留 ZWNJ/ZWJ。（实现：`packages/runtimes/src/nexus_runtimes/native/models/text.py`、`openai_compatible.py`、`protocols/structured.py`；验证：`tests/test_model_terminals.py::test_provider_bound_text_drops_invisible_format_controls`、`test_visible_text_keeps_intentional_joiners` 通过）
- [x] 验证 Chat Completions、Responses、Anthropic Messages 三种协议的 wire 请求均不含 U+200B，并复跑模型适配器相关测试。（`tests/test_model_terminals.py`、`tests/test_native_parity.py`、`tests/test_prompt_cache.py`、`tests/test_public_tools_v2.py` 通过）
- [x] 供应商拒绝时在服务端日志记录有界的 `status/code/type/param/message`，不进入对外错误详情。（实现：`models/errors.py`、两个适配器；验证：`tests/test_model_terminals.py::test_provider_rejection_is_logged_for_operators` 通过）
- [ ] 在真实 SenseNova 会话中重发包含零宽空格的失败请求，确认不再返回 `model_request_rejected`。（待用户侧真实供应商复验）

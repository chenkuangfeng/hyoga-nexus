# 实施与验收清单

- [x] 识别供应商内容安全拒绝并映射为 `model_content_rejected`。（实现：`packages/runtimes/src/nexus_runtimes/native/models/errors.py`；验证：`tests/test_model_terminals.py::test_security_rejection_gets_a_specific_fault_code` 通过）
- [x] 同步核心、前端中英文和模型连接测试文案。（实现：`nexus_core/runtime/failures.py`、`runtimeFailureMessages.ts`、`http/model_settings.py`）
- [x] 复跑模型适配器相关测试并确认通用 `invalid_request_error` 仍映射为 `model_request_rejected`。（`tests/test_model_terminals.py` 通过）
- [ ] 在真实 SenseNova 会话中确认界面显示内容安全拒绝提示。（待用户侧真实供应商复验）

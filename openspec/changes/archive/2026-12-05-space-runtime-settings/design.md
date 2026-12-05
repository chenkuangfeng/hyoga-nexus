# 设计

参考 WeKnora frontend/src/views/settings/TenantInfo.vue 的信息行与权限边界、AgentEditorModal.vue 的运行数值设置；沿用 Nexus EnterpriseSpacePage 的 TDesign tab 和 RuntimeSettingsPage 表单。通过 scope=space 复用表单逻辑，空间模式只向 /api/v1/tenants/{id}/runtime-settings 读写，不依赖 is_platform_admin，不显示可编辑全局硬上限。

新增 tenant_runtime_settings，以 tenant_id 为主键、version 做 CAS、overrides 存部分 budgets/behavior。空字段继承当前平台默认，保存前按合并后的完整 NativePolicy 和全局上限校验；不改变继承的字段不复制成空间覆写。GET 返回当前生效默认、平台继承值、覆写、只读上限、字段元数据和版本；PUT 只接受 overrides、expected_version。owner/admin 逐请求鉴权、审计，跨空间无权限拒绝。

运行提交顺序：智能体显式值 > 当前执行空间默认 > 平台默认，最后应用平台硬上限；只影响新 Run。快照同时记录全局与空间版本，旧 Run 和幂等重放保留已冻结配置。个人创建偏好展示空间合并默认，不能改变其他空间。跨空间切换立即清空编辑状态，epoch 丢弃迟到响应；tab 懒加载，卸载作废请求。所有新增字段/文案六语言同步。

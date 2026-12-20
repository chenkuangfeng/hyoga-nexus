# 运行配置、事件、会话与渠道

## 实时事件

- SSE 路径：鉴权后立即 `db.close()`，之后的重放与状态检查各开短会话（`stream_run_events` 的 `page`、`status` 回调）；通道由 `get_run_channels` 提供（进程内已安装的非 database 通道优先，否则按应用的会话工厂构建 database 通道）。
- 临时事件以 `ephemeral: true` 下发，`sequence` 为其前最后一个持久事件的序号，没有 SSE `id`；`stream.resync` 通知客户端丢弃未入库文本。
- 嵌入模式在 lifespan 内创建引擎与会话工厂、安装通道并启动 `EmbeddedWorkers`，关闭时先停线程再重置通道。

## 会话删除响应

`DELETE /api/v1/tenants/{tenant_id}/sessions/{session_id}?force=true` 请求停止任务并删除会话及产物。完成为 204，处理中为 `202 {"status":"deleting"}`；所有者权限与默认非 force 行为保持不变。生命周期和清理范围见 [平台说明](../../../../packages/platform/docs/session-deletion.md)。

## IM 渠道

IM 渠道接口接受 `personal_binding` 与受约束的 `config` 输入，普通成员以使用权限创建本人连接；`claim-code` 仅所有者可调用。飞书公开回调独立校验加密签名、时间窗口与应用身份；微信轮询拒绝已被替换的二维码结果。接口与数据边界见 [IM 渠道说明](../../../../packages/platform/docs/im-channels.md)。

## 空间运行配置 API

`http/runtime_settings.py` 提供 `GET/PUT /api/v1/tenants/{tenant_id}/runtime-settings`。逐请求校验当前空间 owner/admin。PUT 仅接受完整 `defaults` 与非负严格整数 `expected_version`，拒绝额外字段。版本冲突返回 409，保存仅影响本空间后续 Run。字段与兼容规则见[空间运行配置](../../../../packages/platform/docs/design/settings.md)。

## 运行错误

RunView 包含 `error_details`（受控原因及计数）；终态事件携带同一详情和平台生成的可读 `error_message`。稳定错误码保持兼容，原始供应商错误体不通过接口返回。

### 对话显示偏好接口

`PUT /api/v1/auth/me/preferences` 接受可选 `chat_display` 对象，字段为 `mode: new|all|verbose|off`、`friendly_tool_labels: boolean`、`auto_collapse: boolean`。对象允许局部更新，未知字段拒绝，布尔值严格校验；null 清除该块。返回 `success/data/preferences`，身份与 CSRF 沿用现有偏好接口。更新只影响当前账号的展示，不授予工具或数据访问权限。

### 运行轨迹和上下文来源

轨迹响应的 `context_sources` 是当前 Run 的来源分类计数。执行主体有权读取来源时返回固定分类，缺少记录可为空对象，来源不可见时返回 null。撤权后请求和响应快照为空对象，计量、状态和时间保留。事件分页和 SSE 重放在隐藏 memory.used 或 context.assembled 的载荷时仍保留原事件序号，客户端可沿原游标继续读取。

技能目录 `GET /tenants/{tenant_id}/skills` 的 `codex_unsupported_capability` 返回当前版本声明中首个 Codex 未验证或不支持的能力名，缺省为 `null`。该字段仅反映能力声明，执行方式和工具依赖仍需分别校验。

### 运行时默认选择

个人和企业 `agent-tools` 共用目录。`default_tools` 仅返回 Native 用户工具偏好。`codex` 提供当前空间的 `authoring_tools`、`mcp_configured` 和部署默认值 `startup_timeout_seconds`、`strict_isolation`、`network_access`，供编辑器显示继承值和锁定强制限制。Worker 在执行时核实 CLI。配置异常时不开放动态写入。

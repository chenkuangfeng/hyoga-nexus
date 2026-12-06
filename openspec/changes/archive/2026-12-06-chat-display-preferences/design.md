# 设计

参考本地 WeKnora frontend/src/views/chat/components/AgentStreamDisplay.vue、views/settings/GeneralSettings.vue，保持时间线 42px 缩进、14px 步距和设置行样式；参考 Hermes gateway/display_config.py、gateway/run_turn_progress.py、agent/display.py、hermes_cli/focus_view.py，映射显示模式和友好名称。与 Hermes 跳过重复行不同，简洁模式汇总连续同名成功/进行中调用并显示次数，失败独立且不跨审批/提问合并。

个人偏好合并对照 WeKnora `internal/application/service/user.go:UpdateUserPreferences`：只覆盖提交字段，保留其他偏好；Nexus 增加严格校验与子块字段合并。

复用 users.preferences.chat_display，PUT /api/v1/auth/me/preferences 局部合并已知字段，校验 mode 枚举和严格布尔值，null 清除该块，不迁移数据库。默认 new/true/true。Pinia 从认证用户偏好读取，保存成功才更新，账号切换丢弃在途结果。

渲染前按模板支持的事件白名单过滤空事件，stop 等控制事件保留在原流供终态判断。简洁模式不删除事实记录。隐藏模式保留失败、审批、提问和记忆审核；完成后折叠遵循用户偏好，含失败或交互步骤时保持可见。工具优先复用 toolUi.tools 的多语言名称，未知工具显示通用动作，原名在悬浮提示/调试详情保留。调试只显示已经获授权的时间线数据，不额外请求敏感参数；完整请求仍在现有轨迹查看。

工具过程模式由个人设置统一管理。参考 WeKnora `AgentStreamDisplay.vue` 的末尾活动节点，Native 将公开 `tool.progress` 按调用 ID 投影为运行中步骤的最新进展，并在工具链尾部显示实际正在运行的工具。等待审批、回答或 Run 结束时，尾部停止显示执行中状态。公开正文自然换行，展开的交互内容不做渐隐截断。

纯文本聊天的 Markdown 增强仅在存在待渲染图表时加载 Mermaid，工具进展更新沿用同一增强流程。

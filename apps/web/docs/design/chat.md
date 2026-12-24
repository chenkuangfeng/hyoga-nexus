# 会话、消息渲染与操作

主对话页（`/platform/creatChat` 新建对话；`/platform/chat/:chatid` 会话与运行，路由入口 `views/chat/NexusChatRoutePage.vue`，对话核心 `views/chat/NexusChatPage.vue` 由 `sessionId` 属性驱动）按 WeKnora 复制：会话态的结构与样式取自 `views/chat/index.vue`（`chat-topbar`、`chat_thread`、`chat_scroll_box`、`msg_list`、悬浮的 `chat_composer`、`chat_overlays`），欢迎态取自 `views/creatChat/creatChat.vue`（标题“Hi，我是Nexus”、输入框垂直居中；标题使用 24–28px 响应式字号，与输入框保持 24px 间距，不保留推荐问题占位留白）；窄容器（`compact`）使用 WeKnora 的嵌入布局。数据只来自平台 Run API，不调用 WeKnora 对话接口。旧的 `/platform/native` 地址重定向到上述页面。`/platform/knowledge-bases/:kbId/creatChat` 同样重定向到新建对话页（会话不挂载知识库）。

- `api/native-run-types.ts`：Run、事件、会话等类型与运行时校验，不依赖网络或 i18n，便于测试。
- `api/native-runs.ts`：类型化的请求封装；事件流使用 `@microsoft/fetch-event-source`，携带与 axios 相同的认证头，并从 `Last-Event-ID` 续读。
- `composables/useNativeRun.ts`：提交（每次提交生成幂等键）、跟随事件流、刷新 Run 视图、告警确认、取消、追加提示、回答等待输入。断线后从已持有的序号续读，不重新提交 Run。
- `views/native/nativeRunState.ts`（被对话页复用）：纯状态规则（按序号去重、助手文本按轮拼接、工具调用汇总、各状态下允许的操作）。服务端仍是状态的事实来源，页面不保存权限或终态。

模型输出由 WeKnora 的 Markdown 管线渲染（`botmsg.vue` 与 `AgentStreamDisplay.vue`），输出经 DOMPurify 净化。

- 侧栏会话列表（`components/menu.vue`）只读取平台会话 `listSessions`，展示「我的会话」一个分组；IM、嵌入渠道与 API 文件夹尚未迁移，不生成对应分组。本人拥有的会话提供单条删除菜单与「批量管理」多选批量删除模式（支持全选/反选、底部批量操作栏、50 条自动分批调用 `POST /sessions/batch-delete`、删除前受控并发汇总未另存产物风险提示、后台清理中状态轮询与当前会话被删跳转）。服务端拒绝非本人或跨空间删除，会话删除审计保留，关联 Run 与会话数据按外键级联清除。
- 复用的 WeKnora 组件：`usermsg.vue`、`botmsg.vue`（含 `AgentStreamDisplay` 时间线与回答工具栏）、`MessageTimestamp`、`ChatQuestionMinimap`、`PendingPromptDock`、`ToolApprovalCard`、`AskUserCard`、`Input-field.vue`（`nexusMode`）。调用 WeKnora 接口的 `ChatHeader.vue` 按原模板复制为 `components/NexusChatHeader.vue`。
- 数据适配：`utils/nexusChatTranscript.ts` 把平台消息按 Run 分组为 WeKnora 行（保留原始用户消息和运行中补充指令，每个 Run 一条助手回答），历史回答的时间线由该 Run 的事件重建（打开会话时以最多 4 个并发读取 `GET .../runs/{id}/events`；读取失败时回退为正文）。`utils/nexusAgentEvents.ts` 把 Run 事件映射为 `agentEventStream`：文本、工具调用、`approval.*` → `tool_approval_required`、`input.*` → `agent_prompt_required`（ask_user）。审批参数只经 `GET .../approvals` 取得。
- 运行操作：`composables/nexusChatActions.ts` 由对话页提供；`ToolApprovalCard` 与 `AskUserCard` 检测到它时改调平台审批与回答接口（审批后 `useNativeRun.resume()` 继续跟随），否则保持 WeKnora 原行为。
- 消息操作：复制在前端完成；分叉与回滚调用平台会话消息操作 API，保留授权历史，回滚遇到工具或产物副作用时拒绝；加入知识库打开现有知识编辑器；产物入口切换到会话产物标签；请求信息显示 Run、消息与会话标识。顶栏改名、查看授权、删除会话、沙箱面板、问助手仍为占位。Nexus 输入栏显示 Native Run 当前支持的文本发送、停止、智能体选择，以及主对话页的本地文件快捷上传（回形针按钮、拖拽本地文件与粘贴剪贴板文件，上传至个人工作空间 `/uploads/` 并开启 `auto_rename=true` 原子去重，上传中展示加载芯片并禁用发送，成功后自动挂载为 `file_refs` 引用并驱动右侧栏刷新；已绑定会话中的智能体选择器为只读；紧凑嵌入与只读自动化会话不开放上传）。联网、提及、模型和推理选项暂不显示，待 Run 请求与授权契约接通后再呈现。数据驱动区域在没有数据时与 WeKnora 一样不出现。
- 智能体选择与 WeKnora 一致：输入框左侧的 `agent-mode-btn` 打开 `components/NexusAgentSelector.vue`（按 WeKnora `AgentSelector.vue` 的模板、定位与样式复制，只列平台已发布的智能体，归入「自定义智能体」；不读取 WeKnora 的 store 与接口）。会话已绑定智能体，按钮只读展示当前智能体。
- 对话时间线：思考与工具详情复用 WeKnora e1f9a6166 的 `AgentStreamDisplay.vue`。当前 Run 底部有一张固定四行状态卡，显示头像、当前动作、累计时间和最多三行思考、工具进展及等待状态。工具启动即显示名称，已完成的最近工具仍可见。分段标题沿用 WeKnora 树形折叠并显示思考轮数与工具调用次数。每条 `message.completed` 将此前尚未归档的过程绑定到该段助手回复的标题。工具轮正文保留独立显示，审批、提问和失败仍直接可见。自动记忆、Run 总用时与工具用时可在轨迹查看。
- 上下文用量：输入栏底部控制区（智能体按钮右侧）显示 `components/chat/ContextUsageIndicator.vue` 的圆环与百分比，点击或聚焦打开已用/总量/剩余明细。Native 使用请求输入估算，Codex 使用最后一次调用报告的 `context_input_tokens`（含缓存），未报告时显示未知。窗口采用 `max_context_tokens`；重新打开已完成会话时改用已持久化的模型请求轨迹快照。`run_total_tokens` 是累计计费量，不作为上下文占用；缺少窗口字段的旧记录不显示指示器。
- 运行错误写入回答时间线并弹出提示。输入框支持停止和追加指令。
- 欢迎页不展示宿主沙箱目录。

## 会话与产物永久删除

沿用 WeKnora `frontend/src/components/ChatHeader.vue`、`SessionSidebarRow.vue` 的菜单内确认，文案明确停止任务并删除所有产物。单条删除发送 force 请求（202 时轮询）；批量删除在侧栏「批量管理」中过滤仅本人且非删除中的会话，删除前通过 `sessionBatchDelete.ts` 汇总未另存产物并确认风险，按 50 条分批调用 `POST /sessions/batch-delete` 后分别移除 `deleted` 项、轮询 `pending` 项并汇总提示结果。保留原有组件结构与样式。服务端的永久删除范围依用户要求覆盖产物文件，与参考项目的软删除保留产物语义不同。详见 [平台说明](../../../../packages/platform/docs/session-deletion.md)。

## 请求诊断

轨迹详情按需展开各层估算、首个变化位置及阶段耗时。会话命中率用已报告读取量的请求合计命中 Token 除以这些请求的完整输入合计。缺报不进入分子或分母，旧记录使用已有用量及总量推算。未获得快照权限时不展示诊断。

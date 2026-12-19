# Web 设计

Vue 3、TypeScript、TDesign、Pinia、vue-router（history 模式）、vue-i18n 与 Vite。`apps/web` 是 pnpm workspace，公共包与两个应用的边界见下文。下文页面、组件与业务状态路径相对 `workspace/src`，API、认证与语言路径相对 `core/src`。

员工工作台外壳为 `workspace/src/views/platform/index.vue`，左侧为 `workspace/src/components/menu.vue`，右侧为业务路由与共享的设置、上传任务、命令面板等组件。路由在 `workspace/src/router/index.ts`，登录入口为 `/login`，会话地址为 `/platform/chat/:chatid`。认证与当前企业由 `core/src/stores/auth.ts` 统一管理，布局偏好由工作台 `workspace/src/stores/ui.ts` 管理。平台管理路由已删除，未知地址使用公共 404 页面；独立企业管理应用部署于 `/enterprise/`。生产反向代理需分别为 `/`、`/enterprise/` 和 `/embed/` 配置静态回退，并将 `/api/`、`/wecom/` 转给 API。

模型设置（设置 → 模型管理，`views/settings/NexusModelSettings.vue` 与 `NexusModelEditorDialog.vue`）沿用 WeKnora `ModelSettings.vue`、`ModelEditorDialog.vue` 的布局与样式（类型标签页与计数、搜索、卡片网格、添加卡片、居中编辑抽屉、底部测试连接），数据来自 `api/nexus-models.ts`（`/tenants/{id}/model-settings`）。WeKnora 的一条模型对应 Nexus 的「供应商 + 模型档案」：`views/settings/nexusModelCards.ts`（纯函数，有单元测试）把供应商下的模型展开为卡片，并决定保存时复用已有供应商还是先建供应商（失败重试复用已建供应商）。服务商下拉列出调用者可管理的供应商与「自定义（OpenAI 兼容接口）」；编辑时修改 Key 会轮换整个供应商的 Key，界面提示受影响的模型数。默认模型在卡片菜单中按作用域设置（个人默认；空间共享模型且调用者为管理员时还可设空间默认），卡片显示默认标签。Key 只在提交时发送，提交后清空，不写入浏览器存储。省略 WeKnora 的内置模型、模型目录、调试抽屉、用量对话框、Ollama 与云服务来源。

智能体（`/platform/agents`，`views/agent/NexusAgentList.vue` 与 `NexusAgentEditorModal.vue`）沿用 WeKnora `AgentList.vue`、`AgentEditorModal.vue` 的卡片网格、编辑弹窗外壳（`SettingsModalShell`）与分区样式，只保留 Nexus 支持的四个分区：基本信息、提示词、模型配置（对话模型、温度、最大生成 Token、思考强度、K 单位上下文窗口上限、最大迭代次数、模型调用超时、Run 累计 Token 上限）、模型档案也维护模型上下文窗口（K tokens），智能体可跟随模型或指定更小上限。工具配置（按分组的内置工具目录，显示可写、需审批、只读标记；空间未启用的工具对管理员提供「启用」，对成员不可选）。WeKnora 的这两个组件与其知识库、组织、渠道等 store 深度耦合，因此按其模板与样式重写为 Nexus 版本，原文件保留但不再被路由引用。表单与 `views/agent/nexusAgentForm.ts` 的映射位于共享 Web core（纯函数，有单元测试）：温度与思考强度写入 `budgets.generation`，最大生成 Token、回合、超时与可选累计 Token 上限写入执行预算；累计上限为 0 时不限制，正值时硬性停止。工具写入 `kind=tool` 绑定，保存时保留其他预算键与非工具绑定（如技能）。「保存」= 保存草稿后立即发布新版本；发布失败时保留草稿并提示原因。删除为归档：列表不再显示，已有会话可读但不能继续对话。卡片菜单「开始对话」跳转 `/platform/creatChat?agent=<已发布版本 ID>`，对话页据此预选智能体。

采用现有主色、语义 token、系统字体与 TDesign 组件；按钮与标签提供可读名称，窄屏卡片与操作换行。

主对话页（`/platform/creatChat` 新建对话；`/platform/chat/:chatid` 会话与运行，路由入口 `views/chat/NexusChatRoutePage.vue`，对话核心 `views/chat/NexusChatPage.vue` 由 `sessionId` 属性驱动）按 WeKnora 复制：会话态的结构与样式取自 `views/chat/index.vue`（`chat-topbar`、`chat_thread`、`chat_scroll_box`、`msg_list`、悬浮的 `chat_composer`、`chat_overlays`），欢迎态取自 `views/creatChat/creatChat.vue`（标题“Hi，我是Nexus”、输入框垂直居中；标题使用 24–28px 响应式字号，与输入框保持 24px 间距，不保留推荐问题占位留白）；窄容器（`compact`）使用 WeKnora 的嵌入布局。数据只来自平台 Run API，不调用 WeKnora 对话接口。旧的 `/platform/native` 地址重定向到上述页面。`/platform/knowledge-bases/:kbId/creatChat` 同样重定向到新建对话页（会话不挂载知识库）。

- `api/native-run-types.ts`：Run、事件、会话等类型与运行时校验，不依赖网络或 i18n，便于测试。
- `api/native-runs.ts`：类型化的请求封装；事件流使用 `@microsoft/fetch-event-source`，携带与 axios 相同的认证头，并从 `Last-Event-ID` 续读。
- `composables/useNativeRun.ts`：提交（每次提交生成幂等键）、跟随事件流、刷新 Run 视图、告警确认、取消、追加提示、回答等待输入。断线后从已持有的序号续读，不重新提交 Run。
- `views/native/nativeRunState.ts`（被对话页复用）：纯状态规则（按序号去重、助手文本按轮拼接、工具调用汇总、各状态下允许的操作）。服务端仍是状态的事实来源，页面不保存权限或终态。
- `views/native/NativeWatchdogBanner.vue`（被对话页复用）：运行监督告警条，仅在服务端返回 `attention_required` 且 Run 未结束时显示；三个操作（继续等待、发送提示、取消）都由父组件调用接口后刷新。

模型输出由 WeKnora 的 Markdown 管线渲染（`botmsg.vue` 与 `AgentStreamDisplay.vue`），输出经 DOMPurify 净化。

- 侧栏会话列表（`components/menu.vue`）只读取平台会话 `listSessions`，展示「我的会话」一个分组；IM、嵌入渠道与 API 文件夹尚未迁移，不生成对应分组。本人拥有的会话提供删除菜单，调用 Native 平台接口；服务端拒绝删除活动 Run 或待解决准入记录，会话删除审计保留，关联 Run 与会话数据按外键级联清除。
- 复用的 WeKnora 组件：`usermsg.vue`、`botmsg.vue`（含 `AgentStreamDisplay` 时间线与回答工具栏）、`MessageTimestamp`、`ChatQuestionMinimap`、`PendingPromptDock`、`ToolApprovalCard`、`AskUserCard`、`Input-field.vue`（`nexusMode`）。调用 WeKnora 接口的 `ChatHeader.vue` 按原模板复制为 `components/NexusChatHeader.vue`。
- 数据适配：`utils/nexusChatTranscript.ts` 把平台消息按 Run 分组为 WeKnora 行（保留原始用户消息和运行中补充指令，每个 Run 一条助手回答），历史回答的时间线由该 Run 的事件重建（打开会话时以最多 4 个并发读取 `GET .../runs/{id}/events`；读取失败时回退为正文）。`utils/nexusAgentEvents.ts` 把 Run 事件映射为 `agentEventStream`：文本、工具调用、`approval.*` → `tool_approval_required`、`input.*` → `agent_prompt_required`（ask_user）。审批参数只经 `GET .../approvals` 取得。
- 运行操作：`composables/nexusChatActions.ts` 由对话页提供；`ToolApprovalCard` 与 `AskUserCard` 检测到它时改调平台审批与回答接口（审批后 `useNativeRun.resume()` 继续跟随），否则保持 WeKnora 原行为。
- 消息操作：复制在前端完成；分叉与回滚调用平台会话消息操作 API，保留授权历史，回滚遇到工具或产物副作用时拒绝；加入知识库打开现有知识编辑器；产物入口切换到会话产物标签；请求信息显示 Run、消息与会话标识。顶栏改名、查看授权、删除会话、沙箱面板、问助手仍为占位。Nexus 输入栏只显示 Native Run 当前支持的文本发送、停止和智能体选择；已绑定会话中的智能体选择器为只读。联网、上传、提及、模型和推理选项暂不显示，待 Run 请求与授权契约接通后再呈现。数据驱动区域在没有数据时与 WeKnora 一样不出现。
- 智能体选择与 WeKnora 一致：输入框左侧的 `agent-mode-btn` 打开 `components/NexusAgentSelector.vue`（按 WeKnora `AgentSelector.vue` 的模板、定位与样式复制，只列平台已发布的智能体，归入「自定义智能体」；不读取 WeKnora 的 store 与接口）。会话已绑定智能体，按钮只读展示当前智能体。
- 对话时间线：思考与工具详情复用 WeKnora e1f9a6166 的 `AgentStreamDisplay.vue`。当前 Run 底部有一张固定四行状态卡，显示头像、当前动作、累计时间和最多三行思考、工具进展及等待状态。工具启动即显示名称，已完成的最近工具仍可见。分段标题沿用 WeKnora 树形折叠并显示思考轮数与工具调用次数。每条 `message.completed` 将此前尚未归档的过程绑定到该段助手回复的标题。工具轮正文保留独立显示，审批、提问和失败仍直接可见。自动记忆、Run 总用时与工具用时可在轨迹查看。
- 上下文用量：输入栏底部控制区（智能体按钮右侧）显示 `components/chat/ContextUsageIndicator.vue` 的圆环与百分比，点击或聚焦打开已用/总量/剩余明细。Native 使用请求输入估算，Codex 使用最后一次调用报告的 `context_input_tokens`（含缓存），未报告时显示未知。窗口采用 `max_context_tokens`；重新打开已完成会话时改用已持久化的模型请求轨迹快照。`run_total_tokens` 是累计计费量，不作为上下文占用；缺少窗口字段的旧记录不显示指示器。
- 已去掉 Nexus 自加的元素：运行状态标签、运行停滞告警条（`NativeWatchdogBanner.vue` 保留但不再挂载）、失败与排队提示行。运行失败时与 WeKnora 处理运行级错误相同：错误说明作为回答写入时间线，并弹出错误提示。因此对话页目前没有「继续等待 / 发送提示」与排队位置的入口；取消用输入框的停止按钮，追加指令用运行中的发送。
- 与 WeKnora 仍不同之处：欢迎页不显示宿主沙箱的项目目录条（WeKnora 仅桌面端显示）。
- 尚未完成（见 `openspec/changes/2026-11-04-weknora-chat-dialog/tasks.md`）：完整 `vue-tsc` 与 `pnpm build` 未在受内存限制的环境中验证；浏览器用例未执行。
- 智能体与模型设置页（`2026-11-05-weknora-agent-tool-model-settings`）：已通过 SFC 编译、LESS 编译与针对新文件的 `vue-tsc` 检查；完整 `pnpm build` 与浏览器验证需在内存充足的环境执行。

## pnpm workspace

`core`、`workspace`、`enterprise` 使用唯一锁文件与 `pnpm-workspace.yaml` 的 catalog。`tsconfig.base.json` 开启严格类型检查；两个 Vite 配置调用根 `createWebConfig` 工厂，统一 API 代理、PDF WASM 复制和依赖拆包。工作台保留主页面和 embed 两个入口，管理应用 base 为 `/enterprise/`。

原 `src` 和 `public` 分别移入 `workspace/src`、`workspace/public`；公共 API、认证、主题、编辑器及渠道组件抽到 `core/src`，公共包不引用应用。应用用 `@nexus-web/core/...` 访问公共源码，Vite 排除其依赖预构建并统一 Vue 实例。登录、改密保留原有组件与流程，管理应用登录后进入本应用首页。

工作台恢复浏览器缓存的会话时，首次进入受保护路由前通过 `GET /api/v1/auth/me` 校验身份与所选空间。工作台和管理端共用失效处理：该接口对当前选择的空间返回 404 时清理本地会话，并由路由返回登录页。开发模式会重新免密登录并保存服务端返回的空间 ID，密码模式显示登录表单。

命令面板在打开时加载知识库和智能体候选，会话候选直接读取侧栏缓存。工作台首屏挂载面板时不为这两个候选列表发请求。

当前企业空间的 owner 和管理员由服务端获得 `enterprise` 应用入口。工作台沿用 WeKnora `UserMenu.vue` 的底部菜单布局，在设置下方显示「企业管理」链接。链接在新标签页打开，原工作台保留当前路由和页面状态。生产反向代理和工作台开发代理均提供同源 `/enterprise/`，独立应用读取同一浏览器会话及所选企业，并重新请求 `/auth/me` 校验入口资格。治理操作继续使用原 API 权限。

工作台沿用 WeKnora `menu.vue` 的侧栏图标布局。知识库和智能体的未选中图标由 `core` 静态导入，当前项使用工作台图标蒙版显示品牌色。侧栏折叠后保留图标、可访问名称和键盘导航。

`stores/entries.ts` 按当前企业查询应用入口；不存在的企业、缺失 entries 的旧缓存返回空入口。`scripts/check-boundaries.ts` 检查静态导入、导出和动态导入的方向。平台管理页面、专用模型目录适配器、桌面绑定与自动初始化入口已删除；旧集成页和本地浏览器连接入口已删除，管理端智能体目录承接渠道入口，MCP endpoint 归发布集成；员工端不挂载这些页面。管理端已接入权限外壳、企业/组织/成员/角色治理、策略、智能体与知识库管理、模型与 MCP、存储/检索、工具与技能、渠道、用量、运行状态及审计页面。智能体与知识库完整编辑器及 IM 面板由 core 复用。embed 服务端契约与 MCP 个人 endpoint 尚未完成；双应用完整构建/浏览器验收和工作台产物隔离仍待 E2.8。

认证恢复只使用已有令牌，不尝试桌面自动初始化。注册表单按是否持有邀请令牌分流：自助注册发送企业名称与编码，邀请注册只发送邀请与账号字段。两应用共用 404 页面，已删除的平台管理路由不再挂载应用页面；旧设置参数归一到 `general` 并移除旧 `panel` 参数。工作台改密路由先经过认证，临时密码账号先改密，避免初始化豁免绕过认证。

管理应用只承载本应用的路由；邀请与无企业身份的开户入口以原始 `fullPath` 转交员工应用，保留邀请参数。两个应用的未知路径使用共用 404 组件。

独立浮动助手及页面上下文桥已移除，普通聊天的工具结果卡片和资源刷新通知继续沿用原契约。`workspace/src/stores/pageDrafts.ts` 只管理 `open_page` 结果交给模型/MCP 编辑器的一次性草稿；不存储会话、面板布局或凭据，账号/企业切换时同步清空。同一身份的令牌刷新不丢弃待编辑草稿。智能体和自动化使用的写入授权级别契约保留，助手专用名称、布局、页面授权和个人设置已删除。

## 智能体渠道与 MCP 连接

`/platform/agents/:agentId/channels` 的 IM/embed 标签替代旧集成页；旧链接保留智能体 ID 并迁移到新地址，未指定智能体时进入列表。页面读取服务端的 `can_maintain` 与 `ownership`，只向维护者提供渠道操作。共享的 `core/src/components/IMChannelPanel.vue` 通过 `core/src/api/enterprise-connections.ts` 调用 Nexus 渠道接口：个人微信受企业外部渠道策略限制，企业自建应用从具有 `org:manage` 的配置列表中按智能体、用途和启用状态筛选；没有可选配置时提示联系管理员。企微机器人和 QQ 尚未核验，保持不可创建。二维码内容由 TDesign 在本地编码，不发送给第三方二维码服务；关闭、身份变化和卸载均终止轮询，过期响应不能回写。

账户设置的 `mcp-endpoints` 页面替代旧 MCP 服务集成页，提供只读连接地址和依据 `tools:manage` 授权的创建、编辑、停用、删除、令牌轮换及吊销。知识库用可读名称选择，提交稳定 ID；空知识库范围遵循后端“全部可读库”的含义。工具选项与服务端只读工具白名单保持一致。创建或轮换返回的令牌只保存在当前弹窗内存中，关闭、离开设置、身份变化或卸载时清空；元数据列表不接收令牌字段。所有异步响应和确认操作均校验当前作用域。

当前 MCP endpoint 仍是企业资源，并非个人专属令牌；个人令牌的持有与签发授权待 E2.4/E6 后续实施。embed 标签明确提示后端尚未接入，不创建虚假渠道。独立嵌入客户端保留，不能视作渠道后端已经完成。Ollama/Cloud 配置页、API/CLI/Chrome/Claw 集成页以及本地浏览器连接设置已移除；历史消息中的浏览器工具结果和任务展示继续保留。

## 企业管理端策略与权限

`EnterpriseLayout.vue` 持续挂载侧栏、当前企业和成员企业选择器，业务子路由在右侧 `RouterView` 切换。`enterprise/src/router.ts` 的受保护导航先使 `stores/context.ts` 的业务权限失效，再刷新认证与权限；强制改密优先于业务。普通切页校验期间保留同一账号和企业上次确认的菜单，校验完成后按最新 API 权限更新。菜单快照只用于显示，业务操作仍须通过权限检查。没有 `entries.enterprise` 时显示无权限；权限请求失败时清除菜单快照并展示重试。上下文不持久化权限；账号、企业或管理入口变化立即递增请求代次并清空权限及菜单快照。

`/enterprise/policy` 的 `views/EnterprisePolicy.vue` 调用公共 `core/src/api/enterprise-admin.ts`：GET/PATCH `/tenants/{id}/admin/policy`，组织选项通过 `/org-units/tree` 读取。策略的枚举、布尔值与保留天数经过运行时校验。页面保留服务端快照，`policyChanges` 只提交不同字段；组织配置不可读时保留已有部门 ID，表单只显示配置数量，不暴露内部 ID 或允许手填。保存前说明渠道停用与内容清理后果，显式 null 关闭自动清理。每个请求、确认弹窗及保存结果校验代次，身份变化、权限重载或卸载使原操作失效。

界面参考 WeKnora `Settings.vue` 的设置导航、权限兜底与分组样式，以及 `TenantInfo.vue` 的加载、错误和提交反馈；采用 TDesign 表单与语义主题变量，按 Nexus 的企业策略契约重写，不调用 WeKnora 租户设置接口。首页不展示虚构统计，未迁移业务仅说明状态。开发时工作台链接、邀请与开户转交同主机 5173 端口；生产保持同源路径，查询参数原样保留。

## 管理端成员与邀请

`/enterprise/members` 由 `views/members/MembersPage.vue` 和 `useMemberAdministration.ts` 组成，复用已接通的管理外壳与权限上下文。界面参考 WeKnora `TenantMembers.vue` 的成员/待邀请标签、搜索与角色操作、邀请表单和链接流程，按 Nexus 现有 DTO 重写；不导入工作台组件，审计由独立 AuditPage 承接。成员列表展示 active/suspended，管理 API 以事务锁保护 owner 状态，停用和恢复确认后调用状态端点并刷新行；操作者修改自身状态后重校准认证与企业权限。剪贴板函数迁到 `core`，原工作台路径保留转导出。

公共 `api/enterprise-members.ts` 调用现有 `/tenants/{id}/members`、`members/by-email`、`invitations` 和 `invite-links`，无需本批修改后端契约。管理端成员列表一次返回全部 active/suspended 行，工作台候选接口仍只返回 active 行，搜索分页在客户端完成；响应的企业 ID 必须匹配路径，修改角色的用户 ID 也须匹配请求。人员邀请与链接采用联合类型，链接路径仅允许 `/join?token=...`，不接受外部地址、片段或额外参数。

控制器分别消费两个列表的成功/失败结果；身份、企业、权限代次或管理权限变化立即清表单、临时密码和链接。所有 mutation 的结果与确认回调校验代次，关闭/卸载后旧确认不能发请求；表单秘密在提交时先清除。角色修改/移除要求成员行来自当前列表，前端提供 owner 规则与最后所有者保护，服务端仍在事务中授权。自身变更会刷新 `/auth/me` 与当前企业权限，即使默认企业发生变化也不复用旧权限。

邮箱流程只在选择创建新账号时提交用户名和临时密码；返回值明确区分 invited 与 created。邀请链接的有效期按 1–30 天校验；撤销只影响未完成的邀请/后续链接使用。加入申请已在管理端接通。停用只在 active 与 suspended 间转换，DELETE 仍写入 revoked；企微目录同步不能重激活人工停用成员，离职/移出范围仍撤销成员。工作台旧成员治理页已删除，E2.8 仍需确认工作台产物隔离。

管理端 API 地址与静态页面路径分开：公共 `getApiBaseUrl` 去掉页面 base 末尾的 `/enterprise`，`/enterprise/` 请求 `/api/v1/...`，`/nexus/enterprise/` 请求 `/nexus/api/v1/...`；员工端与其他子路径部署继续保留自身前缀。这样管理页面不会请求不存在的 `/enterprise/api/v1/...`。

## 管理端加入申请审批

成员页第三个标签按需挂载 `JoinRequestsPanel.vue`，承接原工作台审批面板的待处理列表、部门/角色必选和拒绝原因流程，界面继续使用 WeKnora 成员页的表格、反馈与 TDesign 表单模式。列表调用 `/tenants/{id}/join-requests`，批准与拒绝分别 POST `/{application_id}/approve` 和 `/reject`；公共成员客户端校验待处理状态、基础角色与批准回执的用户、角色、active 状态。没有新增后端契约或扩大权限。

申请和部门并行读取，独立消费失败。部门接口需要 `org:manage`，批准接口仍由后端按 `members:manage` 检查；前端只允许从可读列表选启用节点，不能手工绕过。组织路径构建有循环保护。成员权限缺失时不读取申请，组织权限缺失/失败只禁止批准，不阻断拒绝。申请列表失败时不显示成功空态。

组件用代次隔离账号、企业、权限和刷新请求。取消表单清空目标与输入，卸载清空列表；已发出的审批晚到时不得删除新作用域的行或发出成员刷新事件。审批过程中锁定重复提交与关闭，向父页同步忙碌状态；成功批准才通知父页重新读取成员。拒绝确认中说明 7 天冷却，失败保留输入。只显示待处理记录，不用本地缓存生成审批历史。


## 管理端部门组织

`/enterprise/organization` 由 `OrganizationPage.vue` 和 `useOrganizationAdministration.ts` 组合，管理组织节点，成员归属流程由用户管理承接，以及 WeKnora 组织设置的表格、反馈和确认模式。公共 `enterprise-organizations.ts` 调用当前企业 `/org-units` 的树、节点和成员归属接口，运行时校验单根、唯一节点、完整父引用、无环连通结构及回执企业/节点/成员。树遍历与子树排除采用迭代算法，避免深层组织递归溢出。

完整树与可选企业成员并行加载且分别反馈失败；所选节点的直接成员另用请求序号，阻止迟到响应覆盖新选择。企业、账号和权限代次变化同步清空状态；确认还绑定节点选择及成员请求序号。写入后重读树、候选和节点成员，首次分配自动设为主部门等规则由服务端结果决定。移动只提交变化字段，保留未变的停用父节点；根不提供父节点选择。删除既检查已读直接成员，也保留服务端历史关联冲突反馈。

`org:manage` 控制页面与节点操作，`members:manage` 仅额外用于全企业候选列表。按现有接口 `source=wecom` 阻止界面中的节点及归属写入，手工子部门可建在启用的企微父节点下。通用后端接口尚未执行来源只读校验，树 DTO 未暴露手工根的 `external_id`，成员归属无同步来源字段，因而混合根上的同步归属不可完整辨识；来源保护、可辨识契约及同步配置/状态仍待后续实施。


## 企业管理主框架与内容样式

企业管理主框架以当前 workspace 的 `menu.vue` 与 `UserMenu.vue` 为视觉基线，在 `enterprise/src/EnterpriseLayout.vue` 实现独立外壳：260px 可折叠侧栏（折叠 48px）、顶部品牌和折叠按钮、图标导航、固定左下角用户入口。账户弹层提供当前成员身份的企业切换及退出，不提供关闭或返回工作台入口。折叠偏好使用独立本地键，窄窗口展开为 220px；导航区独立滚动，主内容独立滚动。折叠控件与账户入口支持键盘及可读标签，弹层支持 Escape、外部点击关闭与焦点恢复。

工作台菜单包含会话、邀请和资源逻辑，管理端不引入这些依赖，也不互相导入应用组件。认证、企业权限、主题 CSS、TDesign 覆盖、`settings-section.less` 与 `settings-table.less` 由 core 复用；`SettingsModalShell` 继续服务工作台设置与编辑器，管理端业务内容保留公共设置行与表格风格。

概览与策略沿用常规设置行：左侧标签/说明、右侧控件，设置组采用分隔线。成员列表沿用设置页标题、紧凑工具按钮、搜索框及带边框表格；部门页沿用原组织页的双栏尺寸、面板、节点和操作间距。标题使用统一字号令牌，普通内容内边距 40px/48px，成员列表 20px/28px；窄屏内容缩小内边距，设置控件可换行。此次调整不改变 API、权限、表单提交及确认逻辑。


## 企业信息

管理端 `/enterprise/enterprise` 由 `EnterpriseInfo.vue` 编排，公共 `enterprise-info.ts` 校验现有 GET/PATCH `/tenants/current` 的完整详情和目标企业 ID，删除沿用 DELETE `/tenants/{id}`。页面使用公共设置行，owner 可编辑和归档；只有名称/描述变化时才提交，删除确认绑定当前快照名称。权限与作用域代次驱动请求失效，失败保留可重试状态。删除成功清除本地身份，在管理应用内重新登录。企业编码接口和工作台旧管理页隔离仍待后续。


## 角色与权限

`enterprise/src/views/roles/RolesPage.vue` 组合列表、权限选择和成员分配，`useRoleAdministration.ts` 负责服务端目录、操作者授权、表单确认和身份隔离。`core/src/api/enterprise-roles.ts` 消费现有角色与权限接口，运行时校验权限数组、内置标记及角色企业 ID；不改变后端契约。

核心目录/角色/操作者授权全部成功后开放编辑，成员和分配列表独立读取且需成员管理权限。选择范围受当前操作者授权约束，内置角色只读，所有写入确认后执行。写入成功后刷新身份与当前企业权限，区分原写入失败和后续刷新失败；身份代次保证旧操作不能在企业切换后继续刷新和展示成功。部门批量分配按下述流程实现，角色到企业智能体的使用授权按下述流程实现，完整资源管理仍待后续。


部门批量分配复用角色页确认与身份校准，在组织树成功读取后用 `organizationRows` 生成完整路径选项；停用节点不可选。角色目录、成员分配区和部门树分别反馈失败。客户端只提交部门路径对应的稳定 ID 与 `role_id`，对 assigned/skipped 字符串数组及互斥去重做响应校验，结果使用全局反馈跨权限刷新导致的页面卸载展示。服务端在企业锁与同一事务内，先校验成员管理、角色管理和可授予范围，再批量写入；校验助手由单成员与批量接口共用。


角色到企业智能体授权由 `AgentRoleGrantsPanel.vue` 独立编排候选/既有授权加载和确认，复用角色页的身份校准回调。仅列出现有列表可见的 enterprise 资源，按真实名称选择角色与智能体；未解析的授权单独提示。选择目标后回填 view/run，整体替换与空数组撤销由既有 PUT 执行，服务端保留每项授予权限及知识库范围校验。独立加载失败、保存失败保留草稿、选择代次与作用域代次共同阻止过期确认及响应。


## 工作台旧部门设置收尾

工作台设置导航不再注册部门管理，旧 `OrgStructure.vue` 已删除，其组织读写不会再随设置页面打包。旧 `section=org-structure` 保留 `EnterpriseSectionMoved.vue` 迁移说明，依据当前企业服务端 entries 提供显式管理应用链接。开发与生产均在新标签页打开同源 `/enterprise/organization`，企业管理应用继续校准身份和组织权限。旧书签被识别为迁移区，继续展示迁移说明。

旧企业信息页现已由账户成员身份区和独立管理端承接后移除；旧成员治理页也已移除，其他管理配置与产物隔离仍待后续验收，加入企业和企业切换保留账户流程，员工不再提供共享空间管理界面。


## 管理端审计日志

`AuditPage.vue` 与 `useAuditAdministration.ts` 消费现有最近记录接口和 UTC 日期导出，不增加后端契约。列表最多读取 500 条，本地筛选明确只覆盖已加载范围；元数据通过 Vue 文本渲染，未知动作/结果保持原始值。`enterprise-audit.ts` 校验响应结构、自然日有效性与日期差，导出要求 NDJSON Blob，通过认证请求层获取后下载并释放对象 URL。身份/权限代次、列表请求序号和导出请求序号分别阻止过期列表、详情和文件交付。


## 个人退出企业与旧企业信息页移除

`UserProfile.vue` 组合 `CurrentEnterpriseMembership.vue`，后者独立读取有效企业详情，显示真实只读信息与本人角色。退出直接使用现有成员接口，无需先获取全员名单；所有 owner 均禁止直接退出。确认绑定当前企业/账号/角色代次，提交中禁止关闭及重复提交，失败保留状态，成功清除本地身份并在本工作台登录页重新登录。企业变动通知可刷新只读信息，提交期间不因后台通知重置操作锁。旧 `TenantInfo.vue` 和导航被删除，tenant 设置书签及旧路由统一进入 userprofile；治理编辑/删除由 admin 页面承接，不改变服务端行为。


## 工作台旧成员治理页清理

工作台不再注册 members 设置导航，删除旧 `TenantMembers.vue` 和只被其引用的 `JoinApplicationsPanel.vue`。旧 members/部门书签共用参数化 `EnterpriseSectionMoved.vue`，按内部目标枚举构造独立管理应用地址；成员迁移说明提供 members/audit 链接，无入口时说明权限不足，不请求治理接口。成员功能已由管理端成员页、审批面板和审计页承接，前后端真实权限保持不变；共享空间及个人加入/邀请流程保留。

### 企业智能体编辑器复用

完整 Nexus 编辑器、技能面板及表单纯函数位于 `core/src/components/agent-editor/`；头像、模型选项和推理档位辅助同属 core。工作台原辅助函数路径只做兼容转导，避免重复实现。页面各自拥有导航与目录，core 不导入应用；编辑器通过 `open-model-settings` 事件交回导航。`creationScope` 缺省为个人，企业创建走原管理接口。企业 DTO 和知识库候选在 `core/src/api/enterprise-agents.ts` 运行时校验。

编辑器使用请求代次隔离可见性、目标、企业及卸载，保存固定请求企业，写草稿后再次核对代次才发布。发布失败保留 draft ID；目录刷新不卸载编辑器。后台目录仅展示原 API 的可见企业记录，归档与角色使用授权沿用服务端契约。完整管理资源目录、独立恢复、部门/成员分配和真实 API 端到端验收尚未完成。

### 企业知识库目录、编辑与管理员指定

`enterprise/src/views/knowledge` 以组合函数管理原生目录、目标及内容管理员，`core/api/enterprise-knowledge.ts` 校验现有原生知识库与管理员 DTO。只显示所属企业的 enterprise 记录，拒绝不一致的共享标记与重复记录；不通过旧适配器推断归属或管理权限。成员列表独立加载且受 `members:manage` 限制，列表失败不影响已成功加载的管理员撤销。新增使用完整服务端响应，撤销后重读，区别写入失败与写入成功后刷新失败。`KnowledgeContentPage.vue` 按库类型组合文档、FAQ、Wiki 管理，`core/api/enterprise-knowledge-content.ts` 对相同后端契约做运行时响应校验；企业、用户、目标、管理权限和卸载代次阻止迟到结果污染页面，Wiki 编辑提交版本号以展示并发冲突。知识库卡片通过同一客户端调用显式企业路径 DELETE，权限及代次守卫保护确认和回执，成功后重新读取目录。完整设置编辑器中的共享面板沿用组织共享 API，新增和改级别由服务端校验 tenant 可见范围及 `external_sharing`，撤销现有共享仍可执行。当前尚未迁移批量导入导出、标签/目录、分块预览、Wiki 修订历史；共享空间端完整业务验收仍待 E2.8。

身份代次、查询代次与目标代次阻止旧确认和迟到结果污染当前企业；提交中锁定重复写入与目标切换，身份变化仍立即清理状态。完整知识库编辑器及其真实依赖位于 `core/src/components/knowledge-editor/`，通过宿主注入导航、作用域代理隔离异步请求。工作台保留个人创建与设置导航；管理端使用现有企业创建/更新接口，保存时合并原生 settings 快照和未知配置并单次 PATCH，存储/向量绑定只读。创建后读取失败可重试同一 ID。目录受众面板通过现有接口维护成员及部门范围，分别按 `members:manage`、`org:manage` 读取候选；不可读类别原样保留，智能体绑定冲突由服务端拒绝。管理员操作继续按资源权限控制。卡片/面板沿用后台设计，选择目标后将焦点移到管理员区，窄屏表格仅内部滚动。内容页面复用文档/FAQ/Wiki 原生接口，按类型显示 CRUD、上传下载和重新索引能力；版本冲突提示要求重载后重编辑，系统 Wiki 页面只读。管理外壳进入 600px 以下自动收起侧栏，保留手动展开和独立桌面偏好。知识库删除/共享治理仍未完成。

知识库编辑器的类型与索引分层按“类型只决定数据形态，索引只决定召回结构”收敛。新建固定提交 `type: document`，编辑既有 FAQ/Wiki 时保留后端类型且不发送类型变更；FAQ 导航、索引方式与表单从编辑器移除，既有 FAQ 条目继续走内容页原生接口。RAG 勾选由 `vectorEnabled || keywordEnabled` 推导，切换时同时写入两个字段；Wiki 与图谱独立开关，至少保留一种。只有向量通道校验 Embedding 模型，`_check_settings` 的约束相应放宽为 `vector || keyword || wiki || graph`。图谱继续使用 `mode/store/model_id/entity_types/relation_types/instructions/language` 协议：`mode` 是构建算法（实体关系图谱、LightRAG、GraphRAG），`store` 是图存储（内置或已登记 Neo4j），不在两者之间做三选一；Microsoft GraphRAG 的 `language` 默认 `Chinese`。该分层参考 WeKnora `GraphSettings.vue`，并对照 RAGFlow `parser_config.graphrag` 的 `method`、`entity_types` 与 `use_graphrag`，以及其 Light/General/NER 提取方法和社区报告说明；Nexus 不新增 RAGFlow 的 NER 方法或社区参数契约，避免与现有后端流水线不一致。


管理端 `/models` 使用 `core/src/api/enterprise-models.ts` 校验企业路径下的模型设置 DTO，并过滤个人 Provider。页面按 `models:manage` 控制访问；服务端继续负责不可变版本、默认值类型匹配、密钥加密与停用治理。身份/企业/权限变化会作废旧请求。


管理端 `/mcp-endpoints` 复用 `core/api/enterprise-connections.ts` 的企业路径 API 和严格 DTO 解析，使用 `tools:manage` 权限上下文；令牌明文仅保存在页面临时状态，身份、企业或权限代次变化会作废请求并清空秘密。知识库选项以名称呈现，提交稳定 ID；端点执行期的白名单与访问范围仍由 MCP 服务端复核。

MCP 客户端服务目录的交互实现位于 `core/components/mcp-admin/`，工作台工具箱通过兼容薄宿主接入，管理应用用独立 `/mcp-services` 页面组合；管理员权限由宿主服务端上下文注入，非管理成员的工作台保留只读目录。新工具发现后关闭启用状态；每个工具可设置风险和调用审批，降低风险前由界面确认、服务端保留观察风险并计算最终级别。存储配置与工作台产物隔离仍待后续。

## 企微组织来源与状态刷新

组织树与节点 DTO 使用 `sync_managed` 表达结构只读，包含映射外部部门的手工根。成员归属 DTO 使用 manual/wecom/mixed，界面允许设置主部门与撤销手工贡献，pure wecom 删除由前后端共同拒绝；混合来源撤销前提示保留企微贡献。WecomPage 在 requested 状态每 5 秒读取一次现有配置，最多 12 次；完成/失败停止，轮询不重置凭据草稿，代次保护账号、企业、权限、卸载与正在保存的配置。

## 企业编码只读展示

企业详情客户端严格校验 code 为 string/null。管理端 EnterpriseInfo 页面使用既有 SettingsRow、主题与剪贴板工具显示只读编码和复制反馈；空值禁用复制。复制请求与账号/企业/权限、页面代次绑定，切换或卸载后的结果不能污染当前页面。

## 工作台旧模型孤立实现清理

设置只挂载 Nexus 模型页，旧 WeKnora ModelSettings、ModelEditorDialog、ModelDebugDrawer 及独占的 modelProviders/modelProvidersState、modelEditorSourceState、modelCopyName、weknoraCloudModels、browserPairingOrigin 已删除。共享文案及通用 API 不按名称批量移除，依赖包仍被其他页面使用。

聊天工具继续通过 pageDrafts 交付无凭据模型草稿。Nexus 页面等待当前目录加载后一次消费，显式映射 vllm→vision、asr→speech；local 来源提示不支持。模型深链接按实际 profile id 定位且校验 canManage。账号/企业/基础角色变化清空旧页面和表单；对话框以 scope key 重建，关闭/卸载或目标变化使旧测试、供应商→模型写链失效，凭据不保留在重试状态。仅 provider id 用于模型失败后的复用。

## 企业存储与向量库入口隔离

工作台不再导入 StorageBackendSettings/VectorStoreSettings。固定 MIGRATED_ENTERPRISE_SECTIONS 注册表为旧部门、成员、存储与向量库书签提供标题、说明和 企业管理目标；hasOwnProperty 检查防止继承属性成为目标。Settings 保留旧 section 值，并对迁移说明绕过原写页面的角色与能力门槛，说明本身只消费身份 entries，不请求或写入配置。EnterpriseSectionMoved 链接随当前身份变化，不自动跳转，成员旧书签仍提供独立审计入口。

core 的 KBStorageSettings/KBVectorStoreSettings 继续通过真实目录适配器读取可用配置，现有绑定与快捷调用保留。共享适配器和文案不是旧页面的独占资源，不随治理页删除。

## Sandbox 表单的模板状态桥接

`SandboxConfigEditorDrawer.vue` 的 Cube、E2B、Docker 配置和已存密钥标记仍由原来的 reactive 对象管理。模板通过 `connectionForms` Ref 容器读取这些同一代理，使条件分支的模板类型生成与 Vue 自动解包一致；脚本侧校验、密钥占位处理和载荷收集继续读取原对象，不复制表单状态或增加提交字段。

## 企业解析配置

Admin ParserPage 通过 core enterprise-parsers 客户端读取规范管理路径的目录及脱敏配置，owner/admin 角色与服务端写入授权一致。页面沿用 WeKnora 的固定顺序引擎卡片、可用状态 tooltip、SettingDrawer、文档入口、文件类型 chips 和分引擎表单。管理端目录读取使用 `check=true` 实际探测外部引擎；抽屉内的连接测试调用 `POST parser-engines/check`，使用当前草稿并复用已保存密钥，不持久化结果。内置解析显示为 API/worker 进程内执行，不伪造 DocReader 或 gRPC 连接。

PUT 仍是全量替换：合并服务端快照，保留兼容字段，已保存密钥使用六星占位保留或明确删除，布尔值以三态处理。`mineru_tier`、自托管 `mineru_enable_ocr` 等服务端已接受的字段按 WeKnora 表单保留或提交。外部探测对齐 WeKnora：MinerU 先查 `/v1/health` 再回退 `/docs` 并验证 V1 API Key，MinerU Cloud 用空批次检查 401/403，PaddleOCR-VL 用 `GET /layout-parsing` 判断 5xx，PaddleOCR-VL Cloud 只验证 Token 是否存在。

保存确认与请求绑定身份代次；切换企业、账号、角色、权限上下文或卸载清空草稿，迟到响应失效。一次性新密钥提交时从表单清除，回执必须脱敏，保存结果与后续目录刷新分别反馈。MIGRATED_ENTERPRISE_SECTIONS 将 parser 旧入口映射到独立 Admin `/parsers`，不自动跳转。

## 浏览器回归

根包维护 Playwright 和独立类型检查配置，`scripts/run-browser-tests.mjs` 按应用串行启动，`playwright.config.ts` 仅为当前项目启动对应 Vite 服务，不复用其他开发进程。测试使用真实路由与 Vue/TDesign；测试 Vite 配置仅限制依赖扫描/预打包，仍复用应用配置且不替换业务模块。`e2e/fixtures.ts` 统一隔离浏览器身份、明确模拟 API、捕获未声明请求和页面脚本错误。失败截图、trace、HTML 报告按应用归档并由 Git 忽略；浏览器路径可由环境提供，仓库不写机器专属路径。

首批回归修复共享登录卡片的 border-box 缺失，以及整页设置路由背后主布局 600px 最小宽度造成的窄屏溢出；主布局允许窄屏收缩；设置作为弹窗覆盖现有页面，底层目录和对话也不得撑宽视口。

## 构建与类型检查资源控制

`build.mjs` 逐个构建两个应用。`prebundled-vendors.ts` 在主 Rollup 图之前使用同版本 esbuild 串行预打包 TDesign、完整高亮器、KaTeX、SheetJS、VueOffice、PDF.js 和 worker，发布同源、带内容摘要的 ESM。所有模块共用同一官方 Vue 生产运行时与 VueDemi；检测到额外响应式运行时即失败。TDesign CSS 仍由两应用 main.ts 导入；其他预打包依赖若出现未处理 CSS 则失败。VueOffice 保持 Vue 3 入口，PDF worker URL 与 wasm 复制流程保留。Mermaid 发布官方浏览器 ESM 的完整模块闭包，统一 .js 扩展与相对引用，不依赖 CDN。

`build-boundaries.ts` 检查实际生产模块图，禁止工作台包含 enterprise/src，反向同样禁止。它验证应用源码边界，不代替剩余企业治理功能迁移。

`type-check.mjs` 先完整检查 core 并生成临时声明，然后按原 tsconfig 枚举应用的全部源文件。`type-projects.mjs` 根据静态/动态导入和类型导入构建依赖图，将强连通分量保留在同一工程，按依赖优先的原生 TypeScript 引用工程依次运行 vue-tsc。每个业务源文件恰为一个工程的根文件，全部全局声明与模板检查保留；不使用 noCheck 或模板跳过选项。每个编译进程结束后释放模板虚拟代码，临时声明和构建信息仅在各包 node_modules/.cache/nexus-types。本组根文件的别名始终指向源码，只有已检查的依赖使用声明，防止重建时读取自身旧声明并覆盖输入。

声明保留原包的依赖解析位置；`verify-type-resolution.mjs` 验证公共声明的包引用可解析，防止依赖丢失后退化为 any。TDesign 仅有两处类型子路径补丁，见 patches/README.md。此方案采用 Vue 支持的 vue-tsc 声明生成与 [TypeScript 项目引用](https://www.typescriptlang.org/docs/handbook/project-references.html)，不修改业务权限或运行时契约。

Node 默认堆为 768MB，Go 预打包器默认 GOMEMLIMIT=192MiB/GOMAXPROCS=2，均可通过已有环境覆盖；在小内存机器上，构建、类型检查、全量测试与生产浏览器回归应依次执行。子进程被信号终止时会明确输出信号和对应退出码。

## 管理端设置目录与界面来源

导航数据位于 `enterprise/src/navigation.ts`。侧栏按 配置（模型、知识库、工具、智能体）、空间（企业空间、企业策略）、发布集成（MCP服务、IM 集成）、数据与扩展（向量引擎、解析引擎、存储引擎、沙箱引擎、知识图谱）、权限（企业组织、用户、角色）、系统（系统设置、运行状况、审计日志） 排列，复用本地 WeKnora `SettingsModalShell.vue` 的分组标题、直属链接和高亮样式。

WeKnora e1f9a6166 `Toolbox.vue` 的技能与 MCP 注册职责拆分保留，MCP endpoint 属于发布集成。用量从系统设置进入，渠道位于智能体卡片菜单，投稿审核位于技能管理内，长期记忆位于企业空间。过滤后隐藏空菜单，业务写入仍由服务端授权。

分组标题及菜单行的字重、间距和状态来自 components/SettingsModalShell.vue，外层继续使用已确认的工作台式折叠侧栏与底部账户区。折叠后分组显示分隔线，菜单保留可访问名称与悬停提示。菜单名称按业务明确企业空间与企业策略，企业微信保留产品名；页面说明明确真实作用域。

| 管理页面 | 固定版本来源 | 必要适配 |
| --- | --- | --- |
| ParserPage | views/settings/ParserEngineSettings.vue | 保留实际服务端四组参数、密钥三态与全量配置确认；状态区分可用、不可用与规划中，不可用只影响该引擎，卡片同行为等高网格 |
| StoragePage | views/settings/StorageBackendSettings.vue | 保留卡片、新增卡片、更多操作与配置抽屉；提供方顺序与字段条件读取服务端目录，动态渲染基本、连接和高级字段，编辑只改名 |
| VectorStoresPage | views/settings/VectorStoreSettings.vue | 保留提供方卡片、键盘打开、三点菜单、添加卡片与 SettingDrawer 三段布局；新建测试不要求名称并显示成功/失败图标，高级索引可折叠；编辑只改名，引擎/连接/索引只读回显。字段读取服务端能力目录，仅展示可用引擎，内置项只读 |

三页的 .reference.less 保留对应原版卡片样式；只对 grid 最小宽度作窄屏适配。provider-card.less 与原 SVG/查找工具抽入 core，工作台保留兼容导出入口，两应用不互相引用源码。原版不存在的 Nexus 管理能力保留现有设置组件，不伪造上游页面或服务端操作。后续所有来源于 WeKnora 的页面调整也须先阅读对应原文件，并记录必要差异。

企业向量库的创建由服务端在落库前实际探测连接，失败不创建记录；更新接口只接受名称，连接与索引配置创建后不可变。PostgreSQL 与 Milvus 的用户名、密码分别输入，旧 `dsn` / `token` 配置继续兼容；页面仍保留 Nexus 的能力目录与管理员权限校验。

## 发布集成与工具箱

IM 集成由发布集成导航进入，按 WeKnora `IMChannelPanel.vue` 和 `channel-panel-list.less` 展示智能体选择、计数、渠道卡片与新增抽屉。列表与审核访问企业渠道接口，新增访问智能体渠道接口并选择已有的企业微信应用。MCP 发布沿用 WeKnora `McpServerIntegrationSettings.vue` 的卡片、配置与接入两步抽屉及 `mcpServerIntegration.ts` 的客户端示例。企业端与工作台共用 `EndpointToolCards`，按工具计数。旧端点按已授权操作回显，未切换的卡片保留原白名单，启停保留菜单确认。创建或轮换后仅在当前抽屉显示令牌，重新打开时 HTTP JSON 使用占位符。Claude Code 与 stdio 示例始终使用占位符，避免明文进入命令历史或进程参数。工具箱按 WeKnora `Toolbox.vue` 组织标题和标签栏，技能和 MCP 接入各自的新增按钮、搜索与计数，内置工具继续使用企业工具目录接口。

企业知识库和智能体共用 WeKnora 的 `ResourceSortControl.vue`，按后台返回的创建时间、更新时间及名称组织列表。数据扩展的解析、向量和存储沿用各自 WeKnora 设置页，Nexus 图存储复用配置卡片和新增卡片形态。模型编辑器沿用 `ModelEditorDialog.vue` 的类型选择、接入分区及底部测试区。源码与许可见 [WeKnora 声明](weknora-license.txt)。

当前企业管理页面覆盖 Nexus 已提供的服务端能力。与本地 WeKnora 的完整差异包括可写全局模型目录及 Ollama、WeKnoraCloud 来源，知识库和智能体目录的跨空间、收藏与最近访问，发布集成的网页嵌入、外部 API、CLI 和浏览器扩展，以及设置内的沙箱基础设施注册与搜索服务商管理。IM 目录可创建企业微信应用渠道或为当前用户的个人智能体扫码绑定微信，并处理企业审核。其他平台需各自的接入契约和身份能力。

### 六组逐项核对

对照本地 WeKnora `e1f9a6166`。下表记录可对应的原版交互、Nexus 接口和仍存在的差异。

| 入口 | 本地 WeKnora 来源 | Nexus 接入及差异 |
| --- | --- | --- |
| 模型 | `ModelSettings.vue`、`ModelEditorDialog.vue` | 类型、卡片、单表单新增与编辑、复制、删除、探测和调试使用企业模型接口。可写全局模型目录和本地及云来源需要系统能力。 |
| 知识库 | `KnowledgeBaseList.vue`、`KnowledgeBaseEditorModal.vue` | 企业目录、内容及维护使用知识库接口。原版跨空间、收藏与最近访问待补。 |
| 工具 | `Toolbox.vue`、`SkillSettings.vue`、`McpSettings.vue` | 标签内的内置工具、技能和 MCP 注册已接入。浏览器连接入口未纳入侧栏。 |
| 智能体 | `AgentList.vue`、`AgentEditorModal.vue` | 目录、排序、编辑发布和受众经企业智能体接口。原版跨空间、收藏与最近访问待补。 |
| 企业空间 | `TenantInfo.vue`、`MemoryWorkspaceSettings.vue` | 企业资料、策略范围内的长期记忆使用企业接口。 |
| 企业策略 | `TenantInfo.vue`、`AssistantSettings.vue` | 参考空间治理设置行，治理字段由 Nexus 企业策略定义。 |
| MCP服务 | `McpServerIntegrationSettings.vue` | 原版卡片和抽屉承载端点创建、更新和令牌轮换。工具与权限范围由 Nexus 决定。 |
| IM 集成 | `IMChannelPanel.vue` | 原版四步与卡片已接入企业微信 Webhook 和个人微信扫码。文件存储沿用智能体配置。其他平台、通道级文件转存、输出和会话模式待接入。 |
| 向量引擎 | `VectorStoreSettings.vue` | 核验引擎选择、配置抽屉、测试与已连通的向量存储接口。 |
| 解析引擎 | `ParserEngineSettings.vue` | 核验配置卡片、授权、保存确认及密钥保留。 |
| 存储引擎 | `StorageBackendSettings.vue` | 新增卡片、动态配置抽屉、草稿测试与名称-only 更新对齐原版；提供方顺序和字段条件来自服务端 `storage-backend-types` 目录。 |
| 沙箱引擎 | `SandboxSettings.vue`、`SandboxConfigEditorDrawer.vue` | 类型标签、搜索和档位卡片读取管理端 `sandboxes` 接口。配置抽屉展示执行能力、运行策略和验收，企业 owner/admin 与平台管理员可暂停档位或调整超时。Docker daemon 和 SSH 主机身份由部署配置管理；企业 owner/admin 与平台管理员在抽屉维护供应商模板、域名、版本与加密密钥，验证网关能力和策略摘要，并查看实例和重试回收。连接验证与隔离验收分别展示。 |
| 知识图谱 | `VectorStoreSettings.vue` 的后端卡片 | 本地 WeKnora 无独立图存储后台对应页，接入 Nexus 图存储接口。 |
| 企业组织 | `OrganizationSettingsModal.vue`、`TenantMembers.vue` | 企业组织树、子组织和同步来源由 Nexus 组织接口定义。 |
| 用户 | `TenantMembers.vue`、`UserManagement.vue` | Nexus 企业成员、邀请和组织归属使用企业权限和成员接口。 |
| 角色 | `TenantMembers.vue` 的成员角色操作 | Nexus 单独维护自定义角色和受众授权，使用角色接口。 |
| 系统设置 | `GeneralSettings.vue` | 设置行管理主题和二级编辑方式。 |
| 运行状况 | `RuntimeQueues.vue` | Nexus 页面读取并解除阻塞会话，原版队列管理能力待映射。 |
| 审计日志 | `SystemAuditLog.vue` | 通过企业审计接口筛选事件，范围随企业权限变化。 |

## 企业模型操作

企业模型首页参考 WeKnora e1f9a6166 的 `views/settings/ModelSettings.vue`。标题区提供模型测试与添加模型，类型标签显示模型数，搜索匹配展示名、上游模型名和厂商。卡片点击进入编辑，「更多」提供编辑与复制，删除由独立图标确认。删除前检查当前引用，冲突弹窗显示当前企业智能体、知识库和记忆引用计数。卡片弹层按内容宽度布局，支持依次聚焦及 Escape 返回触发按钮。

`ModelEditorDialog.vue` 使用 WeKnora `components/ModelEditorDialog.vue` 的设置抽屉、类型选择、模型来源、接入配置和高级选项。厂商模板提供默认地址及模型候选，支持输入自定义上游模型名。地址和 Key 在同一表单编辑。已保存 Key 以掩码提示，地址变化要求新 Key。保存只为当前模型追加版本。底部连接测试使用当前草稿，对话、向量化和重排可用。修改草稿后原测试结果失效。

`ModelDebugDrawer.vue` 对照 WeKnora 同名组件。调试使用已保存版本。对话、向量化和重排分别展示文本、向量维度与样例、重排分数，视觉和语音支持上传样例文件。企业默认模型和用量报表从系统设置进入。Ollama 下载、WeKnoraCloud、系统内置模型和可写全局目录依赖对应服务端能力。厂商图标来自同版本的 `internal/models/providers/assets/`。

## 用量报表与限额状态边界

UsagePage 是 Nexus 自身用量契约的管理页，沿用现有页面和公共设置样式；WeKnora e1f9a6166 的 ModelSettings.vue 用量对话框实际展示模型资源引用冲突，未将它当作 Token 报表来源。

页面以企业、账号、权限代次和成员/部门目录授权组成作用域键，变化时同步清理数据、草稿、确认与旧请求。必需报表/限额成功后记录 reportGroup，只用该快照解释已返回行；groupBy 是下一次查询的草稿。成员和部门目录分别加载与反馈失败，失败目录不生成可选范围，不阻断企业报表。

新建范围选项携带从目录读取的类型和 ID，不拆分任意范围字符串；确认绑定当时的企业、授权键、范围和正整数 Token 数值。确认持有期间禁止重复打开保存/移除，回调只认当前确认，写入后重新读取服务端报表与限额。失败保留现有列表和草稿；失效的读取、错误、写回与成功提示不会落到新作用域。客户端严格校验计数、正整数限额和已声明的范围，最终授权仍由既有后端负责。


## 双应用资源入口及编辑容器

工作台 Settings 只导入 GeneralSettings、UserProfile、NexusMemorySettings 与旧书签迁移说明，所有角色都不提供空间、模型、工具等设置导航。UserMenu 使用 UI store 弹出设置，保留底层路由；SettingsModalShell 提供焦点循环和关闭后焦点恢复。工作台目录直接读取可见知识库和智能体，使用请求代次隔离身份切换；资源变更通知合并后刷新。知识库内容页位于 `core/src/views/knowledge/KnowledgeBase.vue`，员工工作台与企业内容路由共同加载；页面通过 `scope` 生成列表、详情和 FAQ 导航，并以服务端 `can_edit`、`can_manage` 控制内容维护与治理按钮，旧的共享授权和角色判断只作为字段缺失时的兼容回退。普通 POST knowledge/bases 校验成员身份后返回 Forbidden；admin 创建接口保留 enterprise_kbs:manage 授权，无数据库迁移、不改变已有库归属。

useEditorPresentation 在 core 提供管理端注入的 modal/route/drawer 偏好。EditorDialog、SettingDrawer 与 SettingsModalShell 消费该偏好；没有注入的员工或嵌入页面保留自身行为。路由模式通过 editor 查询参数增加历史，浏览器返回发出关闭；关闭删除该参数。仅编辑位置查询变化不重新加载管理权限，账号/企业变化仍使上下文失效。编辑位置使用组件独立标识，关闭、卸载及迟到导航只清理自身位置，不能影响随后打开的其他编辑器。界面偏好属于当前用户当前浏览器，不作为服务端权限事实。

会话页 NexusChatPage 顶部显示左对齐的“对话 / 轨迹 / 产物”标签。轨迹按 Run 最近活动倒序分组，每个 Run 有独立的折叠按钮，标题分别显示会话内的 Run 编号与主模型轮数。模型请求行分别显示请求序号与 Runtime 轮次，同轮重试及辅助请求不重复计轮。组内按时间正序排列，首条输入与追加消息均可单独查看。模型请求独立成行并列账，工具通过 call id 配对单次结果；记忆从请求快照的 user_memory 块提取并按 Run 去重。表格固定活动、内容、时间、Token 四列和 30px 行高；未选中时铺满区域，选中后显示五类聚焦详情，长内容在面板内部滚动。产物标签复用受认证预览与下载；嵌入式聊天保留紧凑对话。

| 页面/组件 | WeKnora e1f9a6166 来源 | Nexus 必要适配 |
| --- | --- | --- |
| 企业智能体与知识库目录 | views/agent/AgentList.vue、views/knowledge/KnowledgeBaseList.vue、components/ResourceListToolbar.vue、components/css/resource-card.less | `ResourceManagementDirectory` 沿用标题同行操作、左侧目录范围与右侧搜索、20px/28px 内容留白、260px 最小卡宽及 10px 间距。名称排序在当前已加载目录执行，范围及数量来自企业接口。`ResourceDirectoryCard` 保留类型图标、右上更多操作与底部指标，企业管理动作沿用现有授权 |
| 企业知识库内容 | views/knowledge/KnowledgeBase.vue | 员工工作台与企业端共用 `core` 页面，企业宿主只传入 `scope="enterprise"`。使用面包屑、知识库切换、标题行分段页签及内容工具栏；Wiki 来源说明使用标题下轻量提示。文档、问答、Wiki、图谱和图片库继续使用同一套 Nexus 交互，按钮由服务端 `can_edit`、`can_manage` 控制 |
| ModelsPage | views/settings/ModelSettings.vue | 同行标题操作、类型标签、搜索与紧凑卡片。卡片可编辑、复制和删除，连接测试位于编辑抽屉。 |
| ModelEditorDialog | components/ModelEditorDialog.vue、components/settings/SettingDrawer.vue | 以模型为单位编辑接入，复用企业模型版本、加密凭据和草稿测试契约。 |
| ModelDebugDrawer | components/ModelDebugDrawer.vue | 使用已保存版本执行文本、图像或音频调试。 |
| SkillsPage | ToolCatalogPage.vue、views/settings/SkillSettings.vue | 采用与工具管理一致的分组标题、开关与卡片网格样式，按「系统技能 / 我的技能 / 待审核技能」三组展示；保留内置技能批量/单项启停、安装、版本扫描/导出、个人私有技能管理与抽屉内纯文本投稿审核 |
| NexusToolboxMcp | ToolCatalogPage.vue、views/settings/McpSettings.vue | 采用与工具管理一致的分组标题、整组/单项开关与卡片网格样式，保留搜索、新增、编辑、删除、发现及逐工具授权、风险与审批规则 |
| EndpointsPage | views/integrations/McpServerIntegrationSettings.vue、components/css/channel-panel-list.less | 保留发布卡片及操作菜单；签发、轮换、撤销及一次性令牌使用 Nexus 契约 |
| GraphStoresPage | components/css/provider-card.less、views/knowledge/settings/GraphSettings.vue | 原版图谱设置属于单知识库，没有企业图存储登记页；企业页沿用提供方卡片和配置容器，不伪造图抽取功能 |
| SpaceMemorySettings | views/settings/MemoryWorkspaceSettings.vue | 使用既有空间记忆契约、企业模型目录与显式保存；身份变化丢弃旧请求，无定时延迟写入 |

企业组织和用户管理共用管理端 `OrganizationTree.vue`。组织维护只读节点目录，依据直接子节点展示列表。删除是否允许仍由后端校验历史成员关联。用户管理复用已授权的成员目录作为分配候选，按节点成员接口过滤当前列表，权限或身份变化后清理筛选、编辑及待确认操作。表格和编辑交互参照 WeKnora e1f9a6166 的 `TenantMembers.vue` 与 `OrganizationSettingsModal.vue`，组织树采用 Nexus 的单根节点契约。

员工设置使用 `Settings.vue` 的原有专用尺寸和内容留白。管理端系统设置按员工 `GeneralSettings.vue` 使用标题、说明、设置行和同宽控件，两端复用 `BrandColorPicker.vue`，窄屏按可用空间换行。

## 知识库文档目录和上传

员工工作台和企业管理端复用 `core/src/views/knowledge/KnowledgeBase.vue`，并共用 `core/src/components/knowledge/documents/` 中的目录布局、树、新建目录弹窗、文件选择器和上传确认弹窗。目录树及选择器沿用 WeKnora e1f9a6166 的同名组件，上传确认沿用其 `views/knowledge/components/UploadConfirmDialog.vue` 和 `FolderPickerMenu.vue`。确认前可增删文件及调整目标目录，传输保留本地文件夹名称和相对路径。两端使用同一套上传与解析任务队列；`scope` 只决定任务面板返回路径和模型设置跳转，企业或知识库等作用域变化时丢弃待确认批次。企业 Wiki 从「文档」标签进入源文件管理。手动创建目录可保存没有文件的目录，浏览器文件夹选择传入包含文件的路径。

共享内容页的标题行按 WeKnora `KnowledgeBase.vue` 组合面包屑、分隔符和 `secondarycontainer` 分段页签，描述与 Wiki 来源提示依次置于标题下方；上传进度不再占用页头，而是使用右下角任务面板显示目的地、当前文件、总进度和批次计数。上传确认弹窗统一沿用 WeKnora `UploadConfirmDialog.vue` 的 `92vw / 1160px / 85vh / 750px` 外壳及左侧文件区、设置导航、右侧内容区和页脚，两端都可查看并调整本次解析覆盖；窄屏沿用参考实现的堆叠规则，关闭按钮保留品牌色焦点轮廓。企业作用域下知识库切换只列出企业库，面包屑和 FAQ 导航使用 `/knowledge/:kbId/content`，设置按钮交给企业管理目录处理。

知识库内容页按索引策略提供双页签。仅启用 Wiki 时显示 `?tab=wiki` 和 `?tab=graph`，后者直接打开 Wiki 页面关系图；
启用图谱或 GraphRAG 时显示 `?tab=entities` 和 `?tab=graph`，实体页保留实体、关系、分段、社区和状态五个子页签，
图谱页使用独立的 `KnowledgeGraphView.vue` 只展示关系画布。同时启用 Wiki 和图谱时显示 Wiki、实体和图谱三个入口，
Wiki 内部仍以 `wiki_view=graph` 保留页面关系图。旧 `entity-graph` 地址映射到实体页，Wiki-only 的 `graph` 地址保持为
页面关系图。图谱浏览页不再显示快照延迟和画布截断提醒，构建错误与产物缺失仍在实体页的状态中诊断。

Wiki 状态抽屉读取 `/wiki/stats` 与 `/wiki/tasks`，页面和面包屑的 loading 均以 `is_active` 为准；页面打开或收到
Wiki 数据变更时做短时探测，发现 pending 后转为 5 秒轮询，空闲即停止。GraphRAG 状态页读取 `/graph` 的
`ready/latest/history`，构建中每 5 秒刷新，停止后不再轮询。两端路由守卫通过
`core/src/utils/knowledgeNavigation.ts` 识别同一内容页的 `tab/slug/wiki_view/knowledge_id/editor` 变化并直接放行，
避免页签切换触发整页鉴权或权限重载。

`KnowledgeGraphBrowser.vue` 采用左侧 150px 竖向页签和右侧内容区，页签上方不再渲染摘要、刷新、重建或构建错误。
状态页按 Wiki 状态抽屉的标题、指标卡、最近任务和详情层级组织，刷新与重新构建仅在状态页出现。最近任务表支持行点击
和“详情”按钮打开任务抽屉；抽屉从当前 `history` 按任务 ID 派生，轮询更新时自动刷新元数据和进展时间线。旧任务缺少
`progress.events` 时显示空状态。

GraphRAG 实体页只加载实体、关系、分段和社区的列表与详情，不读取概览或渲染关系画布；状态轮询仅在 `ready.id` 改变
或用户手动刷新时重载当前列表。独立图谱页保留概览的加载、失败和请求代次状态，迟到的旧响应不得覆盖新查询；失败提示
可重试，不转换为空图谱。重建期间画布继续使用上一份 `ready` 快照，待新快照就绪后再切换。

文档列表和卡片复用 Web core 的 `DocumentListView.vue`、`DocumentCardView.vue` 及其文件图标、操作菜单和空状态，源自 WeKnora e1f9a6166 的 `views/knowledge/components/` 同名视图。共用工具栏处理目录面包屑、搜索和视图切换，两端读取同一个浏览器视图偏好。标签编辑、解析轨迹、下载、重试、重新索引和删除均由共享页面根据服务端 `can_edit` 展示，企业端不再维护第二套内容页。

### 沙箱引擎配置

企业管理端参照 WeKnora 的 SandboxSettings 与 SandboxConfigEditorDrawer，提供类型页签、搜索、状态卡片、更多菜单和共享 SettingDrawer 编辑器。基本信息、连接参数、资源与超时、高级参数按引擎动态展示。企业 owner/admin 与平台管理员均可新增、编辑和删除共享配置。编辑失败显示刷新与检查提示，保存后打开运行详情，衔接现有连接验证及供应商配置。界面通过配置修订号防止覆盖其他管理员的更新，企业切换时关闭编辑器并忽略过期请求结果。

沙箱配置编辑器使用 SettingDrawer 固定底部反馈区展示保存失败，按 HTTP 状态区分权限、修订冲突、参数与服务故障，保留输入供修正重试；保存条件未满足时显示说明。错误不直接回显原始服务端内容。

### 公开工具展示与启停

工作台工具箱、企业工具目录与共享智能体编辑器复用 `core/src/utils/toolPresentation.ts`。沿用 WeKnora `views/agent/AgentEditorModal.vue` 的标题、开关和风险标签，公开工具只展示一条用途说明和一个启停入口。审批和高风险按所含操作汇总。旧目录保留分组能力。新版使用 WeKnora 工具卡片布局，基础和扩展各自按两列展示，720px 及以下单列。企业工具维护使用原有空间停用/恢复接口，批量停用前确认；失败刷新服务端状态，作用域切换停止后续请求。智能体编辑器的技能分配界面对齐工具分配格式，按分组总开关、两列技能卡片（独立开关与标签）及底部已分配技能预览呈现，切换技能同步补齐当前空间已启用的所需工具并保留不可见历史绑定。

工具箱的工具管理与 MCP 服务注册页不展示页首说明，工具管理不提供手动刷新按钮。MCP 注册隐藏说明提示并保留搜索、新增、发现及管理操作；权限提示和操作错误继续展示。共享 MCP 目录的其他入口沿用原有说明展示。

### 从当前会话整理私有技能

工作台聊天页沿用 WeKnora `views/chat/index.vue` / `components/ChatHeader.vue` 的会话标题栏布局，增加“整理为技能”操作。仅当当前会话智能体版本的工具绑定包含 `search_skills`、`manage_skill`、`save_skill`，会话已有用户消息、Run 空闲且未阻塞并且不是嵌入模式时显示。点击后以本地化指令调用原有 `sendText` 提交普通用户消息；模型被要求只从已验证的对话内容生成新私有草稿，编写完成后直接保存。保存仍经写入策略、私有技能扫描和版本/构建流水线；本功能不自动修改已发布技能或启动后台复盘。

### Workspace 我的记忆分区

`NexusMemorySettings.vue` 对照 WeKnora 固定版本 `e1f9a6166` 的 `frontend/src/views/settings/MemorySettings.vue` 列表工具栏、状态标签、记忆卡片和添加弹层；个人页不承载记忆策略配置，状态依次为生效中、待确认、自动提炼、归档。归档列表来自 owner-scoped `list_memory` 返回值；自动提炼复用主题跟踪数据。类别含事实、偏好、个人信息、长期关注、在办事项，旧 `memory` / `sop` / `profile` 数据继续兼容。智能体编辑器在模型配置之后提供独立记忆区；偏好和个人信息默认常驻，其他类别只通过主动召回或受授权的记忆工具加载。

沙箱引擎 local 表单沿用 WeKnora `SandboxConfigEditorDrawer.vue` 的布局；local 表示 Worker 当前环境直接执行，隐藏不适用的网络、cgroup、CPU、内存和 PID 限额字段，保留超时、环境转发与依赖构建参数，不要求隔离验收或开发认证。

## 会话与产物永久删除

沿用 WeKnora `frontend/src/components/ChatHeader.vue`、`SessionSidebarRow.vue` 的菜单内确认，文案明确停止任务并删除所有产物。Native 删除客户端发送 force 请求；202 时展示删除中并轮询，后台确认完成后再移除侧栏，超时提示后台继续。保留原有组件结构与样式。服务端的永久删除范围依用户要求覆盖产物文件，与参考项目的软删除保留产物语义不同。详见 [平台说明](../../../packages/platform/docs/session-deletion.md)。

个人设置 `IMConnections.vue` 通过共享 `IMConnectionManager.vue` 展示企业机器人和我的机器人，从有使用权的已发布智能体中选择目标；`AgentChannels.vue` 通过 `IMChannelPanel.vue` 提供同样的个人接入入口。平台凭据仅保留在表单内存，切换账号、智能体与卸载时清空；微信过期重绑、一次性认领码和飞书回调地址分别显示。界面参考固定版本 WeKnora `frontend/src/components/IMChannelPanel.vue` 的卡片和配置反馈，适配 Nexus 本人权限、文字私聊与现有 TDesign 面板。配置边界见 [IM 接入说明](../../../packages/connectors/docs/setup.md)。

IM 新建平台按个人（微信、QQ、Telegram）与企业（企业微信、钉钉、飞书、Lark、Slack、Mattermost、云之家）互斥展示；旧连接编辑保留已选平台以兼容历史。企业页说明列出接入渠道及员工绑定流程；个人 IM 的企业机器人、我的机器人区域使用普通段落说明。智能体选择、占位、分组说明和筛选补齐六语言，删除编辑密钥信息框，密钥不回显和空白保留规则不变。四步抽屉继续沿用 WeKnora 固定版本的 `IMChannelPanel.vue`；从普通新增入口必须显式选择智能体，已有筛选或智能体页面可带入选择。

个人 IM 账号绑定沿用 WeKnora `IMChannelPanel.vue` 的平台图标和渠道卡片，将本人绑定操作独立成卡片底部操作区。Nexus 特有的认领流程使用 `IMAccountBindingDialog.vue`：展示机器人与目标智能体、可选择复制的绑定码、按用户语言格式化的有效期和编号私聊步骤，普通文字说明隐私与成功条件。复制复用公共 clipboard 工具并在弹窗内反馈；父组件负责领取中加载、重复操作保护和账号/租户切换后的旧响应隔离。弹窗宽度随视口收缩，使用语义色适配深浅主题；关闭即清除页面中的绑定码。绑定 API 与验证方式保持不变。

## 空间运行配置与智能体继承

沿用WeKnora固定版本设置行布局，空间信息tab直接编辑七项运行默认值，不提供平台继承开关或硬上限输入。保留owner/admin权限、字段校验、CAS冲突、保存中禁用、切换空间清空及迟到响应隔离。删除平台菜单、路由和API客户端。

共享智能体编辑器默认跟随空间，仅可覆盖回合数、累计Token、输出上限和运行时长；移除上下文窗口、超时、重试和细分压缩参数。可从已授权聊天模型列表选择可选摘要模型，空值使用主模型；模型窗口只在模型管理维护。切换继承不删除工具、技能、模型生成参数或其他资源配置。

## 工具结果反馈与请求成本

轨迹按五类活动决定详情：用户、记忆和助手直接显示原问题、去除 XML 外壳的记忆正文、保存的回复结果，不创建标签。工具详情仅本次工具名、参数和一份结果。模型请求唯一使用请求信息/响应信息/工具定义三个标签，最后的工具定义标签仅展示冻结工具名称列表和描述；请求信息保留用量并按对话及调用出现顺序分段展示，工具调用与对应结果共框，响应拆为返回结果与工具调用，不输出 JSON 外壳。trajectoryPresentation.ts 提供纯投影和调用 ID 名称关联，TrajectoryValue.vue 将对象/数组显示为字段/列表，文本保持转义，不执行工具数据。保留 TDesign 标签按钮、方向键/Home/End 和窄屏滚动；字段分区参考 WeKnora tool-results/ResultRow.vue，单次结果参考 McpToolResult.vue。Token 统计口径保持既有实现。

请求信息中的连续工具调用合并到一个框内，按序号依次展示工具名、调用参数与执行结果；未匹配或歧义结果单独保留，无结果调用显示提示。该合并仅影响展示，不改变模型上下文。

运行预算时长显示为分钟（默认 10），全局默认/硬上限与智能体显式时长在界面边界转换秒，其他秒制字段不转换；所有全局字段展示业务说明与范围。失败解释通过共享 `runFailure.ts` 由稳定错误码和白名单诊断生成，活跃时长按分钟展示、模型调用超时按秒展示。最新运行可从 RunView 的详情生成失败消息，较早历史从终态事件恢复；二者不使用旧自由文本和供应商原始异常，也不猜测历史通用预算码的具体来源。

失败回放也覆盖只有用户消息、尚未生成任何助手/工具消息的 Run：在该 Run 最后一条用户消息后显示一次终态原因；最新 Run 可直接用快照诊断，较早 Run 用自身终态事件，不混用后续运行的错误信息。

运行设置不再显示工具结果保留轮数；工具历史由 Runtime 按 Token 预算和重复结果去重处理。

询问用户后的恢复由 useNativeRun 统一处理：使用卡片的请求 ID 提交，成功后失效旧订阅再续接；订阅代次和状态/问题查询序号拦截迟到回写，断流后查状态并从持久序号恢复。完成状态触发已保存消息加载，切换会话后忽略旧消息查询。参考 WeKnora useChatStreamHandler.ts 的等待/恢复状态处理，保留 Nexus 独立 Run 和 SSE 序号契约。

企业 ModelEditorDialog.vue 沿用 WeKnora 的可搜索模型候选模式，模型名与获取按钮同排，输入文本也作为自定义候选，避免 TDesign 空列表无法创建和重复创建行。enterprise-models.ts 提供类型化企业发现接口并校验列表 DTO；API Key 仅按草稿提交，不进本地存储。独立请求序号防止地址、Key、协议、供应商、企业变化和卸载后的旧列表回写；获取不自动保存、不改变当前名称，也不推断模型能力。

运行设置的动态字段目录包含压缩绝对阈值（0 表示仅按比例）；跟随全局默认时与其他托管策略一并移除显式覆盖。比例帮助说明区分基础触发比例、Hermes 小窗口保护和 Nexus 压缩目标，最大生成帮助说明实际输出可因输入占用窗口而下调。

## 压缩轨迹呈现

参考 WeKnora e1f9a6166 的 frontend/src/views/chat/components/AgentStreamDisplay.vue（context_compacted 与 compactionSummaryText）的前后 Token、降级说明与可展开摘要；Nexus 复用现有轨迹表格、键盘选中与详情面板。context_compaction 按 phase 展示为「工具结果整理」「模型摘要」「历史摘录（本地）」，内容列为前后估算及状态，详情用指标卡、可读原因/策略与纯正文展示整理结果；context_summary 展示为「摘要模型请求」，沿用分段请求/响应页签，提供父子跳转。运行中或旧快照缺失值用破折号，不将未知记为零。请求次数与缓存统计排除压缩操作，摘要请求正常参与统计；父操作 Token 消耗列留空，详情明确前后数值为估算。六种语言均有对应文案。

聊天框通过 `nativeRunState.isCompacting` 从当前 Run 的已去重事件派生整理状态，按 operation_id 配对开始/结束。事件回放恢复等待提示；后续模型调用、新 worker 尝试或运行终态清理残留阶段。`ContextCompactionStatus.vue` 按 phase 在消息末尾显示「正在整理工具结果…」「正在生成上下文摘要…」或「正在提取历史摘录…」，旧事件缺少阶段时显示「正在整理上下文…」，使用文本与装饰性 spinner、role=status 和 aria-atomic，遵循 reduced-motion。不新增消息，不显示百分比，结束后恢复既有回复流程；滚动沿用事件更新时的现有自动滚动规则。交互参考 WeKnora AgentStreamDisplay.vue 的压缩阶段与 PendingPrompt/运行状态卡片，但本提示只表达当前阶段，完成详情仍由轨迹承载。

## 对话页产物范围

`NexusArtifactPanel.vue` 在产物列表上方固定显示“本会话 / 全部”，默认本会话，空列表和加载失败时仍可切换。布局与样式参考本地 WeKnora `frontend/src/views/chat/components/ChatArtifactsPanel.vue` 的 `artifact-filters` 和 `components/css/artifact-filter-tabs.less`。与参考实现按消息筛选不同，这里按会话与当前空间授权可见产物筛选；全部调用现有产物库接口，每页 30 条、每个文件取最新版本，沿用卡片预览与下载。会话、企业或用户变化重置范围，卸载与新查询使旧响应失效。

阶段信息由 durable context.compaction.phase 与开始事件共同回放，迟到的阶段事件不会重新激活已完成操作。工具整理详情明确本地规则、不调用模型；model_called=true 或有关联摘要请求时说明实际消耗见请求，否则只有新记录明确为 false 时才能宣称未调用，旧未知记录不猜测。弃用摘要显示「已改用本地历史摘录」、具体原因、合并后估算/接受上限/保护量；已返回但未采用的独立摘要请求显示未采用说明，避免把工具失败、摘要失败和本地整理混淆。

## Codex 失败提示

智能体编辑器说明支持的三种平台模型协议。工作台按稳定错误码提示协议不兼容时的模型选择，按固定枚举解释断流阶段、退出码与诊断，不渲染原始 stderr；旧 Run 不补猜退出码。

## 执行中追加消息

RunView.runtime_type 取自提交时的快照。Codex 在 running 且收到同一 Run 的 runtime.steer_ready 后显示“补充当前任务”，未就绪时发送新一轮。工作台按 directive_id 回放 input.queued、input.injected 和 input.failed，分别统计排队、已接收和未确认。接收仅表示当前 Turn 返回匹配回执。系统不会自动重发未确认指令。

Native 运行中发送的文字通过既有 steer 接口进入当前 Run，原子消费为独立用户消息，在完整工具批次后的轮边界交给模型继续执行。参考本地 Hermes `agent/agent_runtime_helpers.py::apply_pending_steer_to_tool_results`、`agent/turn_iteration_prep.py::_inject_steer_after_newest_tool_result` 与 `agent/prompt_builder.py::steer_user_row` 的 steer 机制；Hermes 另有 interrupt / queue 模式，本页延续当前 steer 交互。Nexus 使用既有 `user_steer` 来源和授权/幂等契约，无需改写工具结果或新增执行。

`nexusChatTranscript.ts` 保留各条用户消息，但同 Run 的消息只聚合为一个助手回答，放在最后一条补充输入之后，只绑定一份完整事件流。尚未持久化的补充消息同样位于当前 Run 回答之前；重新加载历史也遵循该规则。无事件时聚合正文和引用；不同 Run 的回答不会按文本合并。

对话页签使用 v-show 保留聊天滚动容器和消息子组件；轨迹、产物面板独立按当前页签挂载。离开对话后禁止自动滚动、读取隐藏布局或改写阅读跟随状态；返回已加载的对话后重新测量布局和距底部距离，让后台新增内容不会把原阅读位置跳到最新消息。新会话加载时不套用该返回逻辑，沿用原会话加载/滚动流程。此布局保留方式参考 WeKnora chat/index.vue 的 v-show 子页签。





「空间信息」的EnterpriseSpacePage运行配置tab由owner/admin维护本空间七项默认，直接编辑完整值，无平台层、硬上限或恢复继承按钮；切换空间立即清空并作废旧请求。智能体编辑器提供五项预算覆盖与可选摘要模型，其中压缩触发比例使用整数百分比，留空继承空间默认。模型配置另提供“每回合工作记忆”开关：新建时读取个人 Native 默认值，开启时不写入该键，关闭时保存 `budgets.behavior.working_memory=false`；该开关不随“跟随空间运行配置”隐藏，空间运行配置也不新增该字段。

布局参考本地 WeKnora `frontend/src/views/settings/TenantInfo.vue` 的信息行、`AgentEditorModal.vue` 的运行数字字段，沿用既有 Nexus TDesign tabs/表单与窄屏换行。没有跨应用导入；API 类型位于 core，六语言共享 runtimeSettings 消息补齐空间文案。

企业ModelEditorDialog在接入区直接显示聊天/视觉模型上下文窗口(K)，复用现有数值控件、可见标签与说明，默认200、范围1–2000整数。当前版本值回填，保存和连接测试都发送context_window_k；只在模型管理维护容量，不需要员工工作台入口。权限和追加版本API不变，其他类型不发送窗口。布局来源仍为WeKnora ModelEditorDialog接入区，窗口为Nexus已有契约的入口补齐。


### 会话启动反馈

进入已有会话或在欢迎页选择已发布智能体时发起后台预热。发送消息先回显用户气泡，再按提交状态和模型启动事件显示「正在发送」「正在准备回复」「正在等待模型回复」。收到记忆使用事件时即可渲染记忆行；出现正文或工具活动后继续由工具链展示进展。首轮模型请求的轨迹详情显示启动准备耗时及命中的缓存项。

### 对话显示偏好

个人设置→常规设置→对话显示提供简洁（默认）、完整、调试、隐藏，以及友好工具名称和完成后自动折叠（默认开启）。复用 `users.preferences.chat_display` 和认证偏好接口，账号维度持久化；账号切换丢弃在途保存结果。

界面继续沿用本地 WeKnora `frontend/src/views/settings/GeneralSettings.vue` 的设置行与 `frontend/src/views/chat/components/AgentStreamDisplay.vue` 的时间线缩进和步距。显示策略参考本地 Hermes `gateway/display_config.py`、`gateway/run_turn_progress.py`、`agent/display.py`、`hermes_cli/focus_view.py` 的 off/new/all/verbose、friendly_tool_labels；简洁模式聚合连续同名调用并标次数，失败和交互独立，隐藏模式仍保留失败、审批、提问、记忆审核和协作任务。调试详情只使用已授权的时间线字段，缺失参数不补查；完整请求与结果继续由轨迹提供。工具名复用 `toolUi.tools` 的翻译，原名保留在悬浮提示与调试详情。控制事件与无内容事件不生成空节点，无结果不展开空容器。工具链尾部展示正在调用的工具及它们通过 tool.progress 发布的最新进展。展开的思考、用户提问与审批内容由对话区域统一滚动。助手正文统一排在工具链和实时进度之后，新增工具继续插在正文前。追加消息气泡复用提交回执和持久用户消息的同一 ID，消息交错时按 Run 聚合唯一回答。共享 Markdown 保留流式语法稳定处理，已显示的末尾文字使用正常对比度。


轨迹详情的对话正文（含用户、系统和开发者角色）、记忆、压缩摘要及工具结果文本沿用 `documentPreviewMarkdown` 的安全 Markdown 渲染，和模型响应正文一致。`TrajectoryValue.markdown` 默认关闭，仅正文区域开启并递归应用到结构化结果中的文本；工具参数、工具定义的名称与参数结构保留字段原值，工具说明支持 Markdown，对象与数组保留层级。参考 WeKnora 聊天正文的 Markdown 层级，保留轨迹现有布局、净化和窄屏滚动约束。

### Runtime 上下文轨迹

请求详情显示当前 Run 装配的上下文块数。线程重建和已确认同步位置来自 runtime.thread_restarted 与 runtime.thread_synced，按 Run 隔离。读取水位不作为确认序号。原生压缩复用现有压缩阶段提示和轨迹，未报告的指标显示为破折号。

工作台每次打开轨迹时重新读取已授权的请求记录。切换会话后丢弃迟到响应，单次读取失败清除相应 Run 的旧记录。轨迹面板只展示固定来源类别的正整数计数，来源不可见时不再从旧记忆事件恢复内容。没有最终回答时，原生推理仍按推理步骤显示。

### Codex 轨迹检查器

工作台沿用 ChatTrajectory 的请求、响应和工具定义视图。完整回复优先读取 `text`，旧记录回退到 `content`。工具结果和耗时先按同一运行内的调用标识关联，转换桥额外匹配 Codex 投影标识。后续请求中的工具消息可展示回传内容，未匹配的独立结果保留展示，避免按并行完成顺序推断耗时。

### Codex 工具与技能选择

个人与企业编辑器沿用 WeKnora `frontend/src/views/agent/AgentEditorModal.vue` 的禁用卡片和原因提示。选择 Codex 时保留所有入口与卡片，按只读 MCP 白名单、技能执行方式、能力标识和工具依赖限制开关与批量操作。Codex 接管的沙箱依赖和 `run_skill` 不作为平台工具自动绑定。导航计数和预览仅包含兼容选择。

切换运行时保留草稿。基本信息列出冲突绑定，用户可明确移除后保存，或切回 Native。技能目录仅描述当前版本，已固定的旧版可解除绑定，禁止升级至不兼容版本。保存时服务端复核实际版本。

新建时仅 Native 预选用户偏好中的可用工具。切换运行时保留手动选择和已有绑定，加载目录不自动勾选技能。Codex 显示基础指令模式、MCP 配置、严格隔离及平台只读和逐次审批来源。只读访问关闭灰度写工具，保留冲突项供用户处理。

## 智能体能力与个人技能

公开工具开关统一切换当前可绑定能力，`skill` 开关聚合技能检索、加载与个人技能草稿创建、编辑、保存权限，历史部分授权在未主动切换前保持原状。技能绑定自动补齐读取依赖，脚本权限单独检查；历史已导入的系统 `skill-creator` 从目录与表单隐藏，同名空间技能仍只使用自身声明的依赖。Codex 通过服务端目录识别允许的平台回调。个人技能面板用目标智能体控制启用状态，用来源智能体定位草稿和历史版本。预览可选。保存使用已预览的摘要，未预览时自动取得摘要。

### 智能体公开工具目录

工作台个人智能体和企业编辑器共用 `NexusAgentEditorModal`。GET agent-tools 的 catalog_version 为 2 时，public_tools 提供公开名称、层级与动作，internal_operations 仅图片分析作为扩展卡片展示，不计入模型公开工具数，tools 保留原始授权项。公开入口开关只操作对应的可选子项，部分选择不自动补齐。新建时应用 default_tools，编辑时恢复实际绑定。Codex 展示平台接入入口 nexus.toolbox。企业工具目录按同一映射统一启停。智能体卡片 public_tool_count 表示配置入口数，运行时还受部署、场景和实时授权过滤。

### 智能体运行时表单

共享编辑器沿用 WeKnora `views/agent/AgentEditorModal.vue` 的强调行、左右分栏和窄屏纵排。基本信息使用 Native / Codex 分段选择，说明随选择更新。Codex 参数逐行展示，部署强制项锁定。切换时保留未保存的输入，保存 Native 时移除 Codex 覆盖。

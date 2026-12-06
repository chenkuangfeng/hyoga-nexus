# 任务：严格参考 WeKnora 实现聊天对话框

> 状态：已确认（2026-11-04），部分完成。未完成项已在对应条目中注明原因。`[x]` 已完成，`[ ]` 未完成。

## 1. 前置

- [x] 1.1 确认 proposal.md 中的五项决定（全部采用推荐方案）。
- [x] 1.2 对照 WeKnora `e1f9a6166` 的 `views/chat/index.vue` 与 `Input-field.vue`，列出需替换的数据依赖清单。
- [x] 1.3 核对 Nexus 的会话、消息、Run 事件响应结构，确定映射函数的输入类型。

## 2. 数据层

- [ ] 2.1 消息映射模块（未单独实现：页面直接使用 Nexus 的消息与事件类型，未引入 WeKnora 消息模型，因此未做映射层）（Nexus 消息与事件 → WeKnora 消息模型）及单元测试。
- [x] 2.2 会话列表、创建、读取的封装（复用 `api/native-runs.ts`）。
- [x] 2.3 Run 提交、事件订阅、续读与去重接入对话页状态（复用 `nativeRunState.ts`）。

## 3. 页面

- [x] 3.1 路由替换：`/platform/creatChat`、`/platform/chat/:chatid`，以及旧路径的重定向。
- [x] 3.2 侧栏会话列表（已完成：改用平台 `listSessions`，只保留「我的会话」分组；平台暂无改名、置顶、清空、删除接口，会话菜单不提供这些操作，IM/嵌入/API 文件夹待迁移后再加回）。
- [ ] 3.3 消息区（部分完成：实时运行过程复用 `AgentStreamDisplay.vue`，输入区复用 `Input-field.vue`；已持久化消息仍使用本页的气泡与 Markdown 渲染，未复用 WeKnora 的 `botmsg.vue`，工具卡片样式未对齐）。
- [x] 3.4 输入区：发送、停止、排队提示、忙时 steer。
- [x] 3.5 运行监督告警条与等待输入卡片。
- [x] 3.6 按 proposal 第 4 项隐藏或禁用不支持的功能。
- [x] 3.7（加载、空、错误状态；无权限沿用服务端错误信息） 加载、空、错误、无权限状态。

## 4. 清理与合并

- [x] 4.1 助手面板改用主对话页（窄布局 `compact`，已确认：页面上下文芯片、选区、访问级别、子智能体标签页移除；智能体取第一个已发布智能体；历史列表读取平台会话且不提供删除），移除对 WeKnora `views/chat` 与 `api/chat` 的调用。
- [x] 4.2 `/platform/native` 页面合并进新会话页，删除无用组件。
- [x] 4.3 将 `2026-11-04-native-run-workbench` 标记为已被替代，并更新其 tasks.md。

## 5. 测试与验证

- [x] 5.1（已完成：`utils/nexusChatTitle.test.ts`；前端全量测试 2056 项中 2050 通过、5 跳过、1 项原为失败已修复） 组件测试：输入区、告警条、会话页状态。
- [ ] 5.2 `vue-tsc` 类型检查与 `pnpm build`（未完成：本机内存不足，完整构建与类型检查被 OOM 终止；已对改动文件做 SFC 编译检查） 类型检查与 `pnpm build`（需内存充足环境）。
- [ ] 5.3 浏览器用例（未完成：需要后端夹具与浏览器环境）：新建会话、发送、续读、取消、告警操作（需要后端夹具）。

## 6. 文档与收尾

- [x] 6.1 更新 `apps/web/docs/design.md`，记录与参考实现的偏离。
- [ ] 6.2 更新 `docs/roadmap.md`（未完成） 对应进度。
- [ ] 6.3 OpenSpec 规格同步与归档。

## 7. 范围调整：完全复制 WeKnora 界面，缺失功能占位（2026-11-05，已确认）

- [x] 7.0 用户确认 proposal.md「范围调整」的待确认项 1–4（全部采用推荐方案：占位可点击并提示；接入真实审批；打开会话时并发读取历史事件；复制为 Markdown 直接实现）。
- [x] 7.1 对话页按 `views/chat/index.vue` 结构重写，样式原样复制；直接复用 `botmsg`、`usermsg`、`AgentStreamDisplay`、`ChatQuestionMinimap`、`PendingPromptDock`、`MessageTimestamp`。
- [x] 7.2 适配层：Nexus 消息与 Run 事件映射为 `botmsg` 所需的会话对象（含单元测试）；历史 Run 事件按待确认项 3 加载。（`utils/nexusChatTranscript.ts`，单元测试 5 项；事件适配新增审批与追问卡，测试 4 项）
- [x] 7.3 顶栏（`ChatHeader` 的 Nexus 版本）：标题、更多菜单（复制为 Markdown 实现，其余占位）、沙箱开关占位。（`components/NexusChatHeader.vue`）
- [x] 7.4 欢迎页（`creatChat` 的 Nexus 版本）：标题、推荐问题占位区、智能体选择。项目目录条未加：WeKnora 只在桌面端宿主沙箱下显示，Web 端本来不出现。
- [x] 7.5 输入框：恢复 WeKnora 控制栏的全部入口，缺失项为占位。
- [x] 7.6 运行卡片：`AskUserCard` 接入等待输入；`ToolApprovalCard` 按待确认项 2。
- [x] 7.7 侧边与弹层占位：引用、附件预览、沙箱面板、浏览器预览、后台任务。（入口为占位；抽屉本身由数据驱动，无数据时不出现）
- [x] 7.8 统一的占位提示与文案（中英文及其他语言包）；测试断言占位不发出 WeKnora 接口请求。（`views/chat/nexusChatPlaceholders.test.ts`）
- [x] 7.9 更新 `apps/web/docs/design.md`，记录占位清单与仍存在的偏离。
- [x] 7.11 智能体选择改为 WeKnora 的模式按钮加选择器（`components/NexusAgentSelector.vue`）；按用户要求（2026-11-05）去掉 Nexus 自加的运行状态标签、停滞告警条与失败/排队提示行，失败改为 WeKnora 的回答内错误加提示。
- [ ] 7.10 浏览器逐区比对与交互验证（未完成：需要可用的后端、模型与浏览器环境）。

## Hermes steer 回答去重

- [x] 对比 Hermes steer 和 Nexus 消费边界，确认同 Run 继续执行。
- [x] 修复持久化补充消息和实时 pending 消息的单 Run 回答归属，保留跨 Run 回答。
- [x] 覆盖补充、多次补充、刷新、直播、无事件回退及引用，验证并同步规格与模块文档。

验证：`tsx --test src/utils/nexusChatTranscript.test.ts` 14 项通过；`uv run --locked pytest tests/test_native_parity.py -q` 9 项通过；Git 差异检查通过。本次未运行完整类型检查、构建和浏览器测试。补充规格同步至 `openspec/specs/chat-steer/spec.md`；原变更其他未完成验收保留，不整体归档。

- [x] 渲染同一 Run 的工具链后再显示回复，移除流式文字渐隐并回归验证。67 项专项测试、SFC 编译及新增工具晚于回复到达的工作台浏览器用例通过。

- [x] 统一追加消息即时与持久标识，验证相同正文分别发送和交错 Run 的稳定展示。后端追加与幂等、前端会话投影和浏览器气泡接续专项通过。

- [x] 更新工作台阶段性回复、Run 状态和思考流。
- [x] 验证实时事件、重放与工具/审批事件。后端 240 项、前端 51 项专项测试通过，修改的两个 Vue 组件均可编译。
- [ ] 工作台浏览器视觉回归。本机 Vite 在加载依赖时断开连接，专项用例未进入对话断言。

- [x] 兼容 SenseNova 的 `reasoning` 字段，将底部布局按状态、思考、工具排列。8 项模型协议用例与 15 项组件样式检查通过。

- [x] 按 WeKnora 还原对话时间线。58 项投影、历史重放及样式检查通过，修改的 Vue 组件可编译。浏览器专项仍受本机 Vite 依赖请求断连影响。

- [x] 实现三行实时状态卡、分段过程与异常/暂停处理。
- [x] 验证段落归属、固定区域和历史重放并同步规格。60 项专项测试、Vue 编译和 320px 宽度的独立状态卡浏览器检查通过。完整工作台浏览器用例因 Vite 依赖请求断连未完成。

- [x] 复用 WeKnora 过程树并补齐模型等待、无上报工具及快速完成的实时反馈。61 项专项测试、Vue 编译和 320px 状态卡独立浏览器检查通过。
